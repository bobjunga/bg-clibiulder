from __future__ import annotations

import argparse
import sys
from pathlib       import Path
from collections   import deque
from bg_utils      import bgnormstr

class CliArgs:
    def __init__(   self,
                    argv=None,
                    *,
                    prog: str,
                    description: str = None,
                    usage: str = None,
                    options: Any,
                    cmds: list[str] = None,
                    doParse = True,
                    useStdOptions = True,
                ):
        self._argv = argv
        self._parser = argparse.ArgumentParser(
            prog=prog,
            description=description,
            usage=usage,
            add_help=True,
        )
        self._cmds = cmds or []
        self._rest = deque()

        # when cmds is passed in, we pop the first posistional arg and put it in
        # self.cmd if it matches one of the commands. This supports a pattern like
        #       bg-agent classes|apps|<sessionName> <cmd>
        # where unknown first args are assumed to be a <sessionName>
        self.cmd = None

        if useStdOptions:
            self.addStdGlobalOptions()

        for option in options or []:
            *posArgs, kwargs = option if isinstance(option[-1], dict) else (*option, {})
            self.add_argument(*posArgs, **kwargs)

        if doParse:
            self.parse_args()


    def add_argument(self, *posargs, **kwargs):
        try:
            return self._parser.add_argument(*posargs, **kwargs)
        except Exception as e:
            raise Exception(bgnormstr(f"""
                CliArgs: failed to add argument spec.
                    spec: {', '.join(posargs)}, {kwargs}
                    error: {e}
                """))

    def addStdGlobalOptions(self):
        self.add_argument("--pwd", "-C", type=Path)
        self.add_argument("--verbose", "-v", action="count", default=0)
        self.add_argument("--quiet", "-q", action="count", default=0)
        #self.add_argument("--help", "-h")

    def __getattr__(self, name):
        try:
            return getattr(self.ns, name)
        except AttributeError:
            return getattr(self._parser, name)

    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"   {'-'*80}\n", file=sys.stderr)
        self.exit(2, f"*** ERROR: {message} ***\n\n")

    def parse_args(self):
        ns, rest = self._parser.parse_known_args(self._argv)

        self.ns = ns
        self.pwd = getattr(ns, "pwd", None)

        if hasattr(ns, "verbose"):
            self.verbosity = ns.verbose - ns.quiet

        if self.pwd is not None:
            self.pwd = self.pwd.expanduser().resolve()
            if not self.pwd.exists():
                self._parser.error(f"--pwd path does not exist: {self.pwd}")
            if not self.pwd.is_dir():
                self._parser.error(f"--pwd is not a directory: {self.pwd}")

        self._rest = deque(rest)

        if self._rest and self._rest[0] in self._cmds:
            self.cmd = self._rest.popleft()

        return self



    def subArgs(self, *, prog=None, description=None, options=None, cmds=None):
        return CliArgs(
            list(self._rest),
            prog=prog or f"{self._parser.prog} {self.cmd or ''}".strip(),
            description=description,
            options=options,
            cmds=cmds,
        )

    def pop(self, argName: str, defaultValue=None, *, required=None, type_=None):
        required = required if required is not None else defaultValue is None

        if not self._rest:
            if required:
                self._parser.error(f"\n\nError: Missing {argName or 'required argument'}")
            return defaultValue

        val = self._rest.popleft()

        if type_ is None and defaultValue is not None:
            type_ = type(defaultValue)

        if type_ is not None:
            try:
                val = type_(val)
            except Exception:
                self._parser.error(
                    f"\n\nError: Invalid value for {argName}: {val!r} "
                    f"(expected {type_.__name__})"
                )

        return val

    def peek(self):
        return self._rest[0] if self._rest else ""

    def remaining(self):
        return list(self._rest)

    def requireNoMore(self):
        if self._rest:
            self._parser.error(f"\n\nError: Unexpected argument: {self._rest[0]}")
