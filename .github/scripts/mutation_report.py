"""Summarize a finished mutmut run for the mutation workflows.

Reads ``mutmut results --all true`` and, for each surviving mutant,
``mutmut show`` to place it in the source. Standard library only; run it with
the project's mutation environment so ``python -m mutmut`` resolves:

    uv run --no-sync --group mutation python <this file> score --survivors survivors.md
    uv run --no-sync --group mutation python <this file> annotate --survivors survivors.md

``score`` prints only the mutation score (0-100) on stdout and exits 1 when
the run is incomplete. ``annotate`` emits a workflow warning per survivor on
stdout. Both write one ``- path:line: mutant (status)`` line per survivor to
the survivors file, followed by the first diffs.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

DETECTED = frozenset({"killed", "timeout", "segfault", "caught by type check"})
UNDETECTED = frozenset({"survived", "no tests", "suspicious"})
EXCLUDED = frozenset({"skipped"})
INCOMPLETE = frozenset({"not checked", "check was interrupted by user"})

CLASS_SEPARATOR = "ǁ"
RESULT_LINE = re.compile(r"^\s+(?P<name>\S+__mutmut_\d+): (?P<status>.+?)\s*$")
HUNK_HEADER = re.compile(r"^@@ ")
MAX_LOCATED = 200
MAX_DIFFS = 25


class IncompleteRunError(Exception):
    """The results do not describe a complete, scoreable run."""


@dataclass(frozen=True)
class Mutant:
    """One mutant and its mutmut status."""

    name: str
    status: str

    @property
    def function(self) -> str:
        """Name of the function or method the mutant changes."""
        mangled = self.name.partition("__mutmut_")[0].rpartition(".")[2]
        if CLASS_SEPARATOR in mangled:
            return mangled.rpartition(CLASS_SEPARATOR)[2]
        return mangled.removeprefix("x_")


@dataclass(frozen=True)
class Location:
    """Where a mutant sits in the source tree."""

    path: str
    line: int


class Results:
    """Parsed ``mutmut results --all true`` output."""

    def __init__(self, mutants: list[Mutant]) -> None:
        self.mutants = mutants

    @classmethod
    def parse(cls, text: str) -> Results:
        """Parse the results listing, ignoring lines that are not results."""
        mutants = [
            Mutant(match["name"], match["status"])
            for match in map(RESULT_LINE.match, text.splitlines())
            if match
        ]
        return cls(mutants)

    @property
    def survivors(self) -> list[Mutant]:
        """Mutants no test detected, in name order."""
        return sorted((m for m in self.mutants if m.status in UNDETECTED), key=lambda m: m.name)

    def score(self) -> float:
        """Percentage of scored mutants the tests detected.

        Raises:
            IncompleteRunError: No mutants were scored, some were never
                checked, or a status is unknown.
        """
        unknown = sorted(
            {m.status for m in self.mutants} - DETECTED - UNDETECTED - EXCLUDED - INCOMPLETE
        )
        if unknown:
            raise IncompleteRunError(f"unknown mutant statuses: {unknown}")
        incomplete = [m for m in self.mutants if m.status in INCOMPLETE]
        if incomplete:
            raise IncompleteRunError(f"{len(incomplete)} mutants were not checked")
        scored = [m for m in self.mutants if m.status not in EXCLUDED]
        if not scored:
            raise IncompleteRunError("no mutants were scored")
        detected = sum(m.status in DETECTED for m in scored)
        return round(100 * detected / len(scored), 2)


class Locator:
    """Maps a mutant's function-relative diff to a source file and line."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def locate(self, mutant: Mutant, diff: str) -> Location | None:
        """Return the source location of the first changed line, if found."""
        lines = diff.splitlines()
        path = next((line[4:].strip() for line in lines if line.startswith("--- ")), "")
        if not path:
            return None
        source_file = self.root / path
        try:
            source = source_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return Location(path, 1)
        definition = re.compile(rf"^\s*(async\s+)?def\s+{re.escape(mutant.function)}\b")
        start = next((i for i, text in enumerate(source) if definition.match(text)), None)
        if start is None:
            return Location(path, 1)
        removed = self._first_removed_line(lines)
        if removed:
            for index in range(start, len(source)):
                if source[index].strip() == removed:
                    return Location(path, index + 1)
        return Location(path, start + 1)

    @staticmethod
    def _first_removed_line(lines: list[str]) -> str:
        in_hunk = False
        for line in lines:
            if HUNK_HEADER.match(line):
                in_hunk = True
            elif in_hunk and line.startswith("-"):
                return line[1:].strip()
        return ""


class Mutmut:
    """Runs mutmut commands in the project's environment."""

    def __init__(self) -> None:
        self.env = {**os.environ, "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}

    def run(self, *args: str) -> str:
        """Run ``python -m mutmut`` and return stdout; raise on failure."""
        completed = subprocess.run(  # noqa: S603 - fixed module, arguments from mutmut
            [sys.executable, "-m", "mutmut", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=self.env,
            check=False,
        )
        if completed.returncode != 0:
            sys.stderr.write(completed.stdout + completed.stderr)
            raise IncompleteRunError(f"mutmut {' '.join(args)} exited {completed.returncode}")
        return completed.stdout


class Report:
    """Writes the survivors file and optional workflow annotations."""

    def __init__(self, mutmut: Mutmut, locator: Locator) -> None:
        self.mutmut = mutmut
        self.locator = locator

    def write(self, survivors: list[Mutant], out: Path, *, annotate: bool) -> None:
        """Locate each survivor, write the list and the first diffs."""
        entries: list[str] = []
        diffs: list[str] = []
        for index, mutant in enumerate(survivors):
            location = None
            if index < MAX_LOCATED:
                diff = self._show(mutant)
                location = self.locator.locate(mutant, diff)
                if diff and len(diffs) < MAX_DIFFS:
                    diffs.append(f"```diff\n{diff.strip()}\n```")
            place = f"{location.path}:{location.line}" if location else "unknown"
            entries.append(f"- {place}: `{mutant.name}` ({mutant.status})")
            if annotate and location:
                # Workflow commands are read from stdout.
                sys.stdout.write(
                    f"::warning file={location.path},line={location.line},"
                    f"title=Mutant {mutant.status}::{mutant.name} was not detected by any test\n"
                )
        text = "\n".join(entries) if entries else "No surviving mutants."
        if diffs:
            text += "\n\n<details><summary>First diffs</summary>\n\n"
            text += "\n\n".join(diffs) + "\n\n</details>"
        out.write_text(text + "\n", encoding="utf-8")

    def _show(self, mutant: Mutant) -> str:
        try:
            output = self.mutmut.run("show", mutant.name)
        except IncompleteRunError:
            return ""
        return "\n".join(line for line in output.splitlines() if not line.startswith("# "))


class Application:
    """Command-line entry point."""

    @classmethod
    def main(cls, argv: list[str] | None = None) -> int:
        """Run the ``score`` or ``annotate`` command."""
        parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
        parser.add_argument("command", choices=["score", "annotate"])
        parser.add_argument("--survivors", type=Path, required=True)
        parser.add_argument(
            "--only", nargs="*", default=[], help="report only survivors matching these globs"
        )
        args = parser.parse_args(argv)
        mutmut = Mutmut()
        try:
            results = Results.parse(mutmut.run("results", "--all", "true"))
            score = results.score() if args.command == "score" else None
        except IncompleteRunError as error:
            sys.stderr.write(f"Mutation results are invalid: {error}\n")
            return 1
        survivors = [
            m
            for m in results.survivors
            if not args.only or any(fnmatch.fnmatchcase(m.name, glob) for glob in args.only)
        ]
        report = Report(mutmut, Locator(Path.cwd()))
        report.write(survivors, args.survivors, annotate=args.command == "annotate")
        if score is not None:
            sys.stdout.write(f"{score}\n")
        return 0


if __name__ == "__main__":
    sys.exit(Application.main())
