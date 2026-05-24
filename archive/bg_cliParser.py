from __future__ import annotations

import os
import re
import argparse
import argcomplete
import sys
from pathlib import Path
from typing import Literal, Dict, Any

from bg_utils import jsdump, bgnormstr, ExpectedException

_dbg_file = None

def dbg(msg):
    global _dbg_file
    if _dbg_file is None:
        _dbg_file = open("/tmp/bgout.log", "a", buffering=1)  # line-buffered
    _dbg_file.write(msg + "\n")


_TYPE_MAP = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "Path": Path,
}

class CLIFormatter(argparse.RawTextHelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        if usage is None:
            usage = self._format_usage(usage, actions, groups, prefix="")

        # key change: prefix="" removes "usage: "
        return super().add_usage(usage, actions, groups, prefix="")

class BgArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"   {'-' * 80}\n", file=sys.stderr)
        self.exit(2, f"*** ERROR: {message} ***\n\n")

# Global helper function to declare a positional argument to a specific cmd/subCmd.
# Example:
#   cli.cmd("sessions create", args=[pos("agentClass"),pos("sessionID")])
# cmdline: <script> sessions create <agentClass> <sessionID>
def pos(spec:str, **kwargs):
    return {
        **_parseArgSpec(spec, defaultKind="pos"),
        "kwargs": kwargs,
    }


# Global helper function to declare an optional argument to a specific cmd/subCmd.
# Example:
#   cli.cmd("upstreams list", args=[opt("--agent", placement="chain")])
# cmdline: <script> [--agent <name>] upstreams [--agent <name>] list [--agent <name>]
# placement=="cahin"
#    <script> [--agent <name>] upstreams [--agent <name>] list [--agent <name>]
# placement=="parent"
#    <script> upstreams [--agent <name>] list [--agent <name>]
# placement=="local"
#    <script> upstreams list [--agent <name>]
def opt(*spec:str, placement:Literal["local","parent","chain"]="chain", **kwargs):
    return {
        **_parseArgSpec(spec, defaultKind="opt"),
        "placement": placement,
        "kwargs": kwargs,
    }


# CliParser - This implements a DSL for declaring the command line syntax of a
# command line application.
# TODO: consider renaming to CliApp
#
# CmdPaths:
# The first argument to cli.cmd() is a str containing 0 or more tokens. Each token is
# a choice at that sub command position in the actual cmdline. When taken all together
# from all the cli.cmd() calls, they form a command tree.
#
# At each position, there can be one choice whose 'name' is surrounded by <>. Like <name>.
# That means any value at that position in the cmdline that does not match one of the
# regular choices in that position will activate the sub parsing below it and the argument
# cli.name will be set with the value.
#
# Parsed Namespace:
# This class exposes the parsed namespace through its own inteface. That means that
# the methods of this class (cmd,error,parseArgs,parse_args) are reserved words and
# can not be used for argument names in the syntac declaration.
#
# Instead of accessing the parsed values in the returned object from parseArg (aka parse_arg)
# you can access them through the instance of this class. parseArgs still returns the
# namespace object so if you need to use a reserved word cmdline objext, you can by
# accessing it through the returned namespace from parseArgs
#
# <name>Cmd variables:
# Each command position gets an *Cmd argument in the parsed namesapce. The first
# position is rootCmd. Subsequent positions get a <choice>Cmd for each unique choice
# at that position that has sub commands that follow it.
#
# Argument Grammar:
#   [name]                       positional string, required
#   [name:type]                  positional with type
#   [name:type?=default]          optional positional
#   [name:{a|b|c}]                choices
#   [name:...]                    argparse.REMAINDER
#
#   --flag                       boolean store_true
#   --name:type                  option with value
#   --name:type=default           option with default
#   -a|--long                    aliases
#   -v|--verbose:+               count/increment
#   -q|--quiet:-                 count/decrement, if you support that behavior
#
# Argument Examples:
#   "mode:{production|toy}"
#   "n:int?=1"
#   "instructions:... "
#   "--modelID"
#   "--agentClass?"
#   "-C|--pwd:Path=."
#   "-v|--verbose:+"
#   "-q|--quiet:-"
#
# Example:
#   cli = CliParser(prog="bg-agent",
#                   description="bg-agent CLI",
#                   usage="",
#                   args = [
#                       opt("--pwd", "-C", dest="pwd", type=Path, default=Path.cwd()),
#                       opt("-v", "--verbose", action="count", default=0),
#                       opt("-q", "--quiet", action="count", default=0),
#                   ]
#               )
#
#   cli.cmd("init")
#   cli.cmd("sessions    list" )
#   cli.cmd("sessions    create"     , args=[pos("agentClass"),pos("sessionID")])
#   cli.cmd("classes     list" )
#   cli.cmd("upstreams   list"       , args=[opt("--agentClass")])
#   cli.cmd("models      list"       , args=[opt("--agentClass")])
#   cli.cmd("apps        list"       , args=[opt("--agentClass")])
#   cli.cmd("captured"               , args=[pos("idx", type=int)])
#   cli.cmd("<sessionID> reset")
#   cli.cmd("<sessionID> undo"       , args=[pos("n", type=int, nargs="?", default=1)])
#   cli.cmd("<sessionID> tools list")
#   cli.cmd("<sessionID> tools call" , args=[pos("toolName"),  pos("argsJsonStr")])
#   cli.cmd("<sessionID> info")
#   cli.cmd("<sessionID> journal")
#   cli.cmd("<sessionID> context"    , args=[pos("interactionSpec", nargs="?", default="-1")])
#   cli.cmd("<sessionID> apps"       , args=[pos("interactionSpec", nargs="?", default="-1")])
#   cli.cmd("<sessionID> data"       , args=[pos("interactionSpec", nargs="?", default="-1")])
#   cli.cmd("<sessionID> convo"      , args=[pos("interactionSpec", nargs="?", default="-1")])
#   cli.cmd("<sessionID> run", args=[
#       opt("--modelID"),
#       pos("instructions", nargs=CliParser.REMAINDER),
#   ])
#
#   # note that you dont need to capture the namespace returned by parseArgs (aka parse_args)
#   # because cli exposes that namespace of parsed argument values.
#   cli.parseArgs(argv)
#
#   match cli.rootCmd:
#      ...
#     case "sessions":
#        match cli.sessionCmd:
#            ...
class CliParser:
    REMAINDER   = argparse.REMAINDER

    #---------------------------------------------------------------------------
    def __init__(self, prog:str|None=None, *, args:list|None=None, **kwargs):
        self.root = BgArgumentParser(
                        prog=prog,
                        formatter_class=CLIFormatter,
                        add_help=False,
                        **kwargs)
        self.parsers = {(): self.root}
        self.subparsers = {}
        self.features = {}

        self.dynamicTopToken: str | None = None
        self.realTopCommands: set[str] = set()

        for oneArg in args or []:
            self._addArgForPath((), oneArg)

        self.enableHelpFeature()


    #---------------------------------------------------------------------------
    # Instances of this class act like
    #   1) the parsed arguments (returned by parse_args) and
    #   2) the underlying argparse.ArgumentParser
    # So the CLI author can work with this object like both of those classes combined
    # The parsed argument namespace is only available after parseArgs is called
    def __getattr__(self, name):
        ns = self.__dict__.get("argsNS")
        if ns is not None and name in vars(ns):
            return getattr(ns, name)

        attrib = getattr(self.root, name, None)
        if not attrib:
            raise ExpectedException(bgnormstr(f"""
                    CliParser: unknown attribute '{name}'
                """))
        return attrib

    # #---------------------------------------------------------------------------
    # # Override error to better distinguish better the usage and error message
    # # a script calls this when it finds something invalid
    # # This is often called in the case _: indicating that the token is not a known cmd
    # def error(self, message):
    #     self.print_usage(sys.stderr)
    #     print(f"   {'-'*80}\n", file=sys.stderr)
    #     self.exit(2, f"*** ERROR: {message} ***\n\n")

    #---------------------------------------------------------------------------
    # This is the main entry point for declaring the syntax.
    # cmdPath identifies which nested cmd to add the args to.
    # The global helper functions pos() and opt() are used to specify arguments.
    # They accept the same signature as ArgumentParser.add_argument
    # opt() additionally accepts the placement=local|parent|chain parameter
    # - positional (pos) args are order dependent
    # - optional (opt) args are recognized according to opt()'s' placement param
    #     local : only after the cmd specified in cmdPath
    #     parent: before or after the cmd specified in cmdPath
    #     chain : (default) anywhere in the cmdline.
    #
    # Example:
    #   cli.cmd("init")
    #   cli.cmd("sessions    list" )
    #   cli.cmd("sessions    create"     , args=[pos("agentClass"),pos("sessionID")])
    #   cli.cmd("classes     list" )
    #   cli.cmd("upstreams   list"       , args=[opt("--agentClass", placement="chain")])
    #   cli.cmd("models      list"       , args=[opt("--agentClass", placement="chain")])
    #   cli.cmd("apps        list"       , args=[opt("--agentClass", placement="chain")])
    #   cli.cmd("captured"               , args=[pos("idx", type=int)])
    #   cli.cmd("<sessionID> reset")
    #   cli.cmd("<sessionID> undo"       , args=[pos("n", type=int, nargs="?", default=1)])
    # Note that if the first positional token in the cmdline is not one of the known
    # choices [init,sessions,classes,upstreams,models,apps,captured], it will become
    # the value of cli.sessionID and the <sessionID> subparser will be activated
    # meaning the next choices are [reset,undo]
    #
    # Params:
    #    cmdPath : a string of space separated cmmands on the command line
    #              Each token is a choice the caller can select at that point in
    #              the cmd tree. To invoke the specific cmd the caller includes
    #              the same tokens in the same order. On the command line, options
    #              can appear between the cmd tokens.
    #              If a token is surrounded by <> like <name>, it declares 'name'
    #              as an argument at that command position. If the token on the
    #              cmdline does not match one of the cmd tokens at that position
    #              it will be accepted as the value of 'name' and the sub parser
    #              for this cmdPath will be activated.
    #    args    : a list[dict] where the dict are those returned by opt() and pos()
    #              example: args=[opt(...), opt(...), pos(...), pos(...), ...]
    def cmd(self, cmdPath:str, *, args:list|None=None, help:str|None=None, **kwargs):
        args = args or []
        parts = tuple(cmdPath.split())

        if not parts:
            raise ValueError("cmd path must not be empty")

        if any(part.startswith("<") and part.endswith(">") for part in parts[1:]):
            raise ValueError("<name> command path syntax is only supported in the first position")

        if parts[0].startswith("<") and parts[0].endswith(">"):
            self.dynamicTopToken = parts[0]
            realParts = parts
        else:
            self.realTopCommands.add(parts[0])
            realParts = parts

        self._ensureCommandPath(realParts, help=help, parserKwargs=kwargs)

        parser = self.parsers[realParts]
        for oneArg in args:
            self._addArgForPath(realParts, oneArg)

        return self


    def enableVerbosityFeature(self):
        self.features["verbosity"] = True
        self._addArgForPath((), opt("-v", "--verbose", action="count", default=0))
        self._addArgForPath((), opt("-q", "--quiet",   action="count", default=0))

    def enablePwdFeature(self):
        self.features["pwd"] = True
        self._addArgForPath((), opt("--pwd", "-C", dest="pwd", type=Path, default=Path.cwd(), metavar="<path>"))

    def enableFindProjectRootFeature(self, typeFolder:Path|str):
        typeFolder = Path(typeFolder)
        self.features["FindProjectRoot"] = typeFolder

    def enableHelpFeature(self):
        self.features["help"] = True
        self._addArgForPath((), opt("--help", "-h", action="store_true", dest="help", default=False))

    #---------------------------------------------------------------------------
    # After building the CliParser, a cli script must call one of these

    # aliase for parse_args
    def parseArgs(self, argv=None, namespace=None):
        return self.parse_args(argv, namespace=namespace)

    # Call this to pass in the actual cmdline args to parse and to finallize the
    # syntaxt building. All building method calls must be done before this call.
    # When argv is None it retrieves them from sys.argv
    def parse_args(self, argv=None, namespace=None):
        if "_ARGCOMPLETE" in os.environ:
            self._fixupArgcompleteEnv()
        argcomplete.autocomplete(self.root)

        argv = self._fixupDynamicTopArgv(argv)
        self.argsNS = self.root.parse_args(argv, namespace)

        # these suppress the 'positional arguments:' and "otpions:" auto generated
        # sections. We wait until after the cmdline is parsed b/c it could have side
        # effects
        self.root._positionals.title = argparse.SUPPRESS
        self.root._positionals._group_actions.clear()
        self.root._optionals._group_actions.clear()

        if "help" in self.features and self.argsNS.help:
            self.root.print_help()
            print()
            self.root.exit(0)

        if "verbosity" in self.features:
            self.argsNS.verbosity = self.argsNS.verbose - self.argsNS.quiet

        if "pwd" in self.features and self.argsNS.pwd:
            os.chdir(self.argsNS.pwd)

        if "FindProjectRoot" in self.features:
            self.argsNS.projectRoot = None
            p = Path.cwd()
            for folder in [p, *p.parents]:
                if (folder / self.features["FindProjectRoot"]).is_dir():
                    self.argsNS.projectRoot = folder
                    break

        return self.argsNS

    ############################################################################
    ### Private Interface

    def _ensureCommandPath(self, parts: tuple[str, ...], *, help=None, parserKwargs=None):
        parserKwargs = parserKwargs or {}

        for i, cmdName in enumerate(parts):
            path = parts[:i]
            newPath = parts[:i + 1]
            parentParser = self.parsers[path]

            if path not in self.subparsers:
                dest = "rootCmd" if not path else f"{path[-1].strip('<>')}Cmd"
                self.subparsers[path] = parentParser.add_subparsers(
                    dest=dest,
                    required=False,
                    parser_class=BgArgumentParser,
                )

            if newPath in self.parsers:
                continue

            kwargs = parserKwargs if i == len(parts) - 1 else {}
            oneHelp = help if i == len(parts) - 1 else None

            parser = self.subparsers[path].add_parser(cmdName, help=oneHelp, **kwargs)
            self.parsers[newPath] = parser

            if i == 0 and cmdName.startswith("<") and cmdName.endswith(">"):
                argName = cmdName[1:-1]
                self._addArgForPath(newPath, pos(argName))

    def _fixupDynamicTopArgv(self, argv):
        if self.dynamicTopToken is None:
            return argv

        if argv is None:
            argv = sys.argv[1:]
        else:
            argv = list(argv)

        idx = self._firstNonOptionIndex(argv)
        if idx is None:
            return argv

        first = argv[idx]

        if first in self.realTopCommands:
            return argv

        if first == self.dynamicTopToken:
            return argv

        return argv[:idx] + [self.dynamicTopToken] + argv[idx:]

    def _firstNonOptionIndex(self, argv: list[str]) -> int | None:
        i = 0

        while i < len(argv):
            word = argv[i]

            if word == "--":
                return i + 1 if i + 1 < len(argv) else None

            if not word.startswith("-") or word == "-":
                return i

            action = self.root._option_string_actions.get(word)

            if action is None:
                return i

            # store_true/store_false/count/etc. consume no value
            if action.nargs == 0:
                i += 1

            # normal store option: --pwd PATH / -C PATH
            elif action.nargs is None:
                i += 2

            # one explicit arg
            elif action.nargs == 1:
                i += 2

            # fixed number of args
            elif isinstance(action.nargs, int):
                i += 1 + action.nargs

            else:
                # nargs like "?", "*", "+" are hard to infer safely here.
                # Treat next token as consumed if present and not another option.
                if i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                    i += 2
                else:
                    i += 1

        return None

    def _addArgForPath(self, path:tuple[str, ...], oneArg:dict):
        if isinstance(oneArg, str):
            oneArg = _parseArgSpec(oneArg)

        if oneArg["kind"] == "pos":
            self._addArg(path, self.parsers[path], oneArg)
            return

        placement = oneArg.get("placement", "chain")

        match placement:
            case "local":
                self._addArg(path, self.parsers[path], oneArg)

            case "parent":
                if not path:
                    self._addArg(path, self.parsers[path], oneArg)
                else:
                    self._addArg(path[:-1], self.parsers[path[:-1]], oneArg)
                    self._addArg(path, self.parsers[path], oneArg)

            case "chain":
                for i in range(0, len(path) + 1):
                    onePath = path[:i]
                    self._addArg(onePath, self.parsers[onePath], oneArg)

            case _:
                raise ValueError(f"unknown option placement: {placement!r}")

    def _addArg(self, path: tuple[str, ...], parser: BgArgumentParser, oneArg: dict):
        if oneArg["kind"] == "opt":
            existing = set(parser._option_string_actions)
            requested = set(oneArg["args"])

            if existing & requested:
                return

            if self._optionExistsInAncestors(path, requested):
                oneArg = self._withSuppressDefault(oneArg)

        try:
            parser.add_argument(*oneArg["args"], **oneArg["kwargs"])
        except Exception as e:
            raise Exception(bgnormstr(f"""
                CliParser._addArg:
                    error: {e}
                """))

    def _optionExistsInAncestors(self, path: tuple[str, ...], requested: set[str]) -> bool:
        for i in range(0, len(path)):
            ancestorParser = self.parsers[path[:i]]
            existing = set(ancestorParser._option_string_actions)

            if existing & requested:
                return True

        return False

    def _withSuppressDefault(self, oneArg: dict) -> dict:
        return {
            **oneArg,
            "kwargs": {
                **oneArg["kwargs"],
                "default": argparse.SUPPRESS,
            },
        }


    def _fixupArgcompleteEnv(self):
        import shlex

        if self.dynamicTopToken is None:
            return

        compLine = os.environ.get("COMP_LINE")
        compPoint = os.environ.get("COMP_POINT")

        if not compLine or compPoint is None:
            return

        compPoint = int(compPoint)

        # Only look at text up to cursor.
        beforeCursor = compLine[:compPoint]

        try:
            words = shlex.split(beforeCursor)
        except ValueError:
            return

        if not words:
            return

        # words[0] is program name
        argv = words[1:]

        idx = self._firstNonOptionIndex(argv)
        if idx is None:
            return

        first = argv[idx]

        if first in self.realTopCommands:
            return

        if first == self.dynamicTopToken:
            return

        fixedArgv = argv[:idx] + [self.dynamicTopToken] + argv[idx:]

        fixedWords = [words[0]] + fixedArgv
        fixedLine = " ".join(shlex.quote(w) for w in fixedWords)

        # Preserve trailing space, which matters during completion.
        if beforeCursor.endswith(" "):
            fixedLine += " "

        os.environ["COMP_LINE"] = fixedLine
        os.environ["COMP_POINT"] = str(len(fixedLine))

        # Bash argcomplete also uses these in some paths.
        os.environ["COMP_WORDS"] = fixedLine
        os.environ["COMP_CWORD"] = str(idx + 2)



def _parseArgSpec(spec: str, *, defaultKind:str="pos") -> Dict[str,Any]:
    if isinstance(spec, tuple):
        if len(spec) == 1:
            spec = spec[0]
        else:
            return {
                "kind" : "opt"
                        if any(name.startswith("-") for name in spec)
                        else defaultKind,
                "args"  : spec,
            }

    #namesPart, _, metaPart = spec.partition(":")
    # namesPart, *rest = re.split(r'[:=]', spec, maxsplit=1)
    # metaPart = rest[0] if rest else ""
    parts = re.split(r'([:=])', spec, maxsplit=1)
    if len(parts) == 1:
        namesPart = parts[0]
        metaPart = ""
    elif parts[1] == '=':
        namesPart = parts[0]
        metaPart = parts[1]+parts[2]
    else:
        namesPart, _, metaPart = parts

    # print(f"\n!!! spec='{spec}' ")
    # print(f"!!! parts='{parts}' ")
    # print(f"!!! namesPart='{namesPart}' ")
    # print(f"!!! metaPart='{metaPart}' ")

    names = tuple(namesPart.split("|"))

    kind = (
        "opt"
        if any(name.startswith("-") for name in names)
        else defaultKind
    )

    kwargs = {}

    # choose dest/name from the first position
    args = names

    if metaPart:
        _applyMeta(metaPart, kwargs)

    # shorthand: --flag means store_true
    if kind == "opt" and not metaPart:
        kwargs["action"] = "store_true"

    return {
        "kind": kind,
        "args": args,
        "kwargs": kwargs,
    }


def _applyMeta(meta:str, kwargs: dict):
    # remainder
    if meta == "...":
        kwargs["nargs"] = argparse.REMAINDER
        return

    # count shorthand
    if meta == "+":
        kwargs["action"] = "count"
        kwargs.setdefault("default", 0)
        return

    # optional marker
    optional = False
    if meta.endswith("?"):
        optional = True
        meta = meta[:-1]

    # default value
    if "=" in meta:
        optional = True
        meta, defaultStr = meta.split("=", 1)
        kwargs["default"] = _coerceDefault(defaultStr, meta)
        kwargs["type"] = _TYPE_MAP.get("str", "str")

    if meta.endswith("?"):
        optional = True
        meta = meta[:-1]

    if optional:
        kwargs["nargs"] = "?"

    # choices: {production|toy}
    if meta.startswith("{") and meta.endswith("}"):
        kwargs["choices"] = meta[1:-1].split("|")
        return

    # type
    if meta:
        kwargs["type"] = _TYPE_MAP.get(meta, meta)


def _coerceDefault(value: str, typeName: str):
    if value == "." and typeName == "Path":
        return Path.cwd()

    typ = _TYPE_MAP.get(typeName)
    if typ is None:
        return value

    if typ is bool:
        return value.lower() in ("1", "true", "yes", "on")

    return typ(value)
