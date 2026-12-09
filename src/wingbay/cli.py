"""Command-line interface: argument parsing, confirmation, output, and exit codes."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import TextIO

from wingbay import VERSION
from wingbay.core.commands import WingetCommand
from wingbay.core.planner import Request
from wingbay.core.ports import BrokerState, CancelToken, Progress
from wingbay.core.selection import Selection
from wingbay.core.service import PackageService, Proposal
from wingbay.exceptions import AppError, ConfirmationRequiredError, PlanError
from wingbay.models import (
    Action,
    DisplayText,
    ExitCodes,
    ItemResult,
    ItemStatus,
    Package,
    PlanItem,
    Route,
    RunSummary,
)

logger = logging.getLogger(__name__)


class ExitCode(IntEnum):
    """Process exit codes; documented in the README."""

    OK = 0
    ERROR = 1
    USAGE = 2
    ITEMS_FAILED = 3
    NEEDS_CONFIRMATION = 4
    INTERRUPTED = 130


class BrokerAdmin:
    """Broker install, status, and uninstall, supplied by the composition root."""

    def __init__(
        self,
        state: Callable[[], BrokerState],
        install: Callable[[], None],
        uninstall: Callable[[], None],
    ) -> None:
        self.state = state
        self.install = install
        self.uninstall = uninstall


@dataclass(frozen=True, slots=True)
class Check:
    """One doctor result."""

    name: str
    ok: bool
    detail: str


@dataclass(frozen=True, slots=True)
class Location:
    """One file or folder WinGBay uses, for ``wingbay config path``."""

    name: str
    path: Path


class Parser:
    """Build the argument parser."""

    @staticmethod
    def build() -> argparse.ArgumentParser:
        """Return the parser for ``wingbay`` and ``wgb``."""
        parser = argparse.ArgumentParser(
            prog="wingbay",
            description="Bulk WinGet install, upgrade, and uninstall. "
            "Run without a command for the interactive view.",
        )
        parser.add_argument("--version", action="version", version=f"wingbay {VERSION}")
        parser.add_argument(
            "--demo",
            action="store_true",
            help="use synthetic packages; nothing on this PC changes",
        )
        parser.add_argument("--config", metavar="PATH", help="settings file to use")
        parser.add_argument(
            "--log-level",
            choices=["debug", "info", "warning", "error"],
            default="warning",
            help="diagnostics on stderr (default: warning)",
        )
        commands = parser.add_subparsers(dest="command", metavar="COMMAND")

        listing = commands.add_parser("list", help="list installed packages")
        listing.add_argument("--upgradable", action="store_true", help="only packages with updates")
        listing.add_argument("--json", action="store_true", help="print JSON")

        search = commands.add_parser("search", help="search the configured sources")
        search.add_argument("query")
        search.add_argument("--json", action="store_true", help="print JSON")

        for name, verb in (("upgrade", "upgrade"), ("install", "install")):
            command = commands.add_parser(name, help=f"{verb} packages by exact id")
            command.add_argument("ids", nargs="*", metavar="ID")
            if name == "upgrade":
                command.add_argument(
                    "--all",
                    action="store_true",
                    help="every upgradable, unpinned package",
                )
            Parser._run_options(command)

        uninstall = commands.add_parser("uninstall", help="uninstall packages by exact id")
        uninstall.add_argument("ids", nargs="+", metavar="ID")
        uninstall.add_argument(
            "--confirm-uninstall",
            action="store_true",
            help="required: confirm that these packages will be removed",
        )
        Parser._run_options(uninstall)

        broker = commands.add_parser("broker", help="manage the optional elevated broker")
        broker.add_argument("action", choices=["status", "install", "uninstall"])

        commands.add_parser("doctor", help="check WinGet, the module, and the broker")

        config = commands.add_parser("config", help="show where WinGBay keeps its files")
        config.add_argument("action", choices=["path"])
        config.add_argument("--json", action="store_true", help="print JSON")
        return parser

    @staticmethod
    def _run_options(command: argparse.ArgumentParser) -> None:
        """Options shared by commands that change packages."""
        command.add_argument("--yes", "-y", action="store_true", help="do not ask to confirm")
        command.add_argument(
            "--dry-run", action="store_true", help="show the plan and change nothing"
        )
        command.add_argument("--json", action="store_true", help="print JSON")
        command.add_argument(
            "--print-winget-commands",
            action="store_true",
            help="print the plain winget command for each item, to run it yourself",
        )


class Cli:
    """Run one non-interactive command against a PackageService."""

    def __init__(  # noqa: PLR0913 - collaborators injected by the composition root
        self,
        service: PackageService,
        *,
        broker_admin: BrokerAdmin | None = None,
        doctor: Callable[[], list[Check]] | None = None,
        out: TextIO | None = None,
        err: TextIO | None = None,
        stdin: TextIO | None = None,
        locations: Callable[[], list[Location]] | None = None,
    ) -> None:
        self._service = service
        self._locations = locations
        self._broker_admin = broker_admin
        self._doctor = doctor
        self._out = out or sys.stdout
        self._err = err or sys.stderr
        self._stdin = stdin or sys.stdin

    def run(self, args: argparse.Namespace) -> ExitCode:
        """Dispatch ``args`` to a command and return the exit code."""
        commands: dict[str, Callable[[argparse.Namespace], ExitCode]] = {
            "list": self._list,
            "search": self._search,
            "upgrade": self._change,
            "install": self._change,
            "uninstall": self._change,
            "broker": lambda a: self._broker(a.action),
            "doctor": lambda _: self._check(),
            "config": self._config,
        }
        command = commands.get(args.command)
        if command is None:
            self._say(f"Unknown command {args.command}", error=True)
            return ExitCode.USAGE
        try:
            return command(args)
        except ConfirmationRequiredError as err:
            self._say(str(err), error=True)
            return ExitCode.NEEDS_CONFIRMATION
        except AppError as err:
            self._say(f"Error: {DisplayText.clean(str(err))}", error=True)
            return ExitCode.ERROR

    # Commands

    def _list(self, args: argparse.Namespace) -> ExitCode:
        packages = self._service.installed()
        if args.upgradable:
            packages = [p for p in packages if p.is_upgradable]
        self._packages(packages, as_json=args.json)
        return ExitCode.OK

    def _search(self, args: argparse.Namespace) -> ExitCode:
        self._packages(self._service.search(args.query), as_json=args.json)
        return ExitCode.OK

    def _change(self, args: argparse.Namespace) -> ExitCode:
        action = Action(args.command)
        requests = self._requests(action, args)
        if not requests:
            self._say("Nothing to do.")
            return ExitCode.OK
        proposal = self._service.propose(requests)
        overrides = {item.package.id: Route.USER for item in proposal.plan.needs_choice}
        if overrides:
            proposal = self._service.propose(requests, overrides)
        # A JSON run keeps stdout for the summary, so the plan goes to stderr.
        self._show_plan(proposal, as_json=args.json and args.dry_run,
                        to_err=args.json and not args.dry_run)  # fmt: skip
        if args.print_winget_commands and not args.json:
            self._show_commands(proposal, to_err=not args.dry_run)
        if args.dry_run:
            return ExitCode.OK
        self._confirm(proposal, args)
        summary = self._service.run(proposal.plan, self._progress(args.json), CancelToken())
        self._show_summary(summary, as_json=args.json)
        return ExitCode.OK if summary.all_succeeded else ExitCode.ITEMS_FAILED

    def _broker(self, action: str) -> ExitCode:
        if self._broker_admin is None:
            self._say("The elevated broker is not available on this system.", error=True)
            return ExitCode.ERROR
        if action == "install":
            self._say("Installing the broker; Windows will ask for administrator approval.")
            self._broker_admin.install()
        elif action == "uninstall":
            self._say("Removing the broker; Windows will ask for administrator approval.")
            self._broker_admin.uninstall()
        self._say(f"Broker: {self._broker_admin.state()}")
        return ExitCode.OK

    def _check(self) -> ExitCode:
        checks = self._doctor() if self._doctor is not None else []
        for check in checks:
            mark = "ok  " if check.ok else "FAIL"
            self._say(f"{mark}  {check.name}: {DisplayText.clean(check.detail)}")
        return ExitCode.OK if all(c.ok for c in checks) else ExitCode.ERROR

    def _config(self, args: argparse.Namespace) -> ExitCode:
        locations = self._locations() if self._locations is not None else []
        if args.json:
            rows = [
                {"name": loc.name, "path": str(loc.path), "exists": loc.path.exists()}
                for loc in locations
            ]
            self._out.write(json.dumps(rows, indent=2) + "\n")
            return ExitCode.OK
        TableWriter.write(
            self._out,
            ("What", "Path", "Exists"),
            [(loc.name, str(loc.path), "yes" if loc.path.exists() else "no") for loc in locations],
        )
        return ExitCode.OK

    # Helpers

    def _requests(self, action: Action, args: argparse.Namespace) -> list[Request]:
        """Resolve ids to packages for ``action``."""
        ids: list[str] = list(dict.fromkeys(args.ids))
        if action is Action.INSTALL:
            return [Request(self._find(package_id), action) for package_id in ids]
        installed = {p.id.casefold(): p for p in self._service.installed()}
        if action is Action.UPGRADE and getattr(args, "all", False):
            if ids:
                msg = "Give package ids or --all, not both"
                raise PlanError(msg)
            eligible = [
                p for p in installed.values() if p.is_upgradable and Selection.is_bulk_eligible(p)
            ]
            return [Request(p, action) for p in eligible]
        requests: list[Request] = []
        for package_id in ids:
            package = installed.get(package_id.casefold())
            if package is None:
                msg = f"{package_id} is not installed"
                raise PlanError(msg)
            requests.append(Request(package, action))
        return requests

    def _find(self, package_id: str) -> Package:
        """Find a catalog package by exact id."""
        for package in self._service.search(package_id):
            if package.id.casefold() == package_id.casefold():
                return package
        msg = f"No package with id {package_id} in the configured sources"
        raise PlanError(msg)

    def _confirm(self, proposal: Proposal, args: argparse.Namespace) -> None:
        """Require the confirmation the plan needs.

        Raises:
            ConfirmationRequiredError: If the run is not confirmed.
        """
        plan = proposal.plan
        if plan.has_uninstall and not getattr(args, "confirm_uninstall", False):
            msg = "Uninstall removes packages: add --confirm-uninstall to proceed."
            raise ConfirmationRequiredError(msg)
        if args.yes:
            return
        if not self._stdin.isatty():
            msg = "Not a terminal: add --yes to run without a prompt."
            raise ConfirmationRequiredError(msg)
        self._out.write(f"Run {len(plan)} item(s)? [y/N] ")
        self._out.flush()
        answer = self._stdin.readline().strip().lower()
        if answer not in {"y", "yes"}:
            msg = "Cancelled; nothing changed."
            raise ConfirmationRequiredError(msg)

    def _progress(self, quiet: bool) -> Callable[[Progress], None]:  # noqa: FBT001
        """Return a progress sink that prints final item states."""

        def show(progress: Progress) -> None:
            if quiet or not progress.status.is_final:
                return
            detail = f" - {DisplayText.clean(progress.detail)}" if progress.detail else ""
            self._say(f"[{progress.seq}] {progress.status}{detail}")

        return show

    def _packages(self, packages: Sequence[Package], *, as_json: bool) -> None:
        """Print packages as a table or JSON."""
        if as_json:
            rows = [
                {
                    "id": p.id,
                    "name": p.name,
                    "installed": p.installed_version,
                    "available": p.available_version,
                    "source": p.source,
                    "pinned": p.pinned,
                }
                for p in packages
            ]
            self._out.write(json.dumps(rows, indent=2) + "\n")
            return
        if not packages:
            self._say("No packages.")
            return
        rows_text = [
            (
                p.name,
                p.id,
                p.installed_version or "",
                p.available_version or "",
                p.source or "",
            )
            for p in packages
        ]
        TableWriter.write(self._out, ("Name", "Id", "Installed", "Available", "Source"), rows_text)

    def _show_plan(self, proposal: Proposal, *, as_json: bool, to_err: bool = False) -> None:
        """Print the plan with routes and the UAC prompt estimate."""
        plan = proposal.plan
        if as_json:
            rows = [
                {
                    "seq": i.seq,
                    "action": str(i.action),
                    "id": i.package.id,
                    "version": i.target_version,
                    "route": str(i.route),
                    "reason": str(i.decision.reason),
                    "wingetCommand": WingetCommand.text(i),
                }
                for i in plan.items
            ]
            body = {"items": rows, "prompts": proposal.expected_prompts}
            self._out.write(json.dumps(body, indent=2) + "\n")
            return
        rows_text = [
            (str(i.seq), str(i.action), i.package.id, i.target_version or "",
             str(i.route), str(i.decision.reason))
            for i in plan.items
        ]  # fmt: skip
        out = self._err if to_err else self._out
        TableWriter.write(out, ("#", "Action", "Id", "Version", "Route", "Why"), rows_text)
        for warning in proposal.warnings:
            self._say(f"Warning: {warning}", error=to_err)
        for note in (proposal.blocked_note, proposal.broker_note):
            if note is not None:
                self._say(f"Note: {note}", error=to_err)
        self._say(f"UAC prompts expected: {proposal.expected_prompts}", error=to_err)

    def _show_commands(self, proposal: Proposal, *, to_err: bool) -> None:
        """Print the plain winget command for each item."""
        self._say("WinGet commands (run them yourself in a terminal):", error=to_err)
        for item in proposal.plan.items:
            if item.route is Route.ADMIN:
                self._say("  # needs a terminal opened as administrator", error=to_err)
            self._say(f"  {WingetCommand.text(item)}", error=to_err)

    def _show_summary(self, summary: RunSummary, *, as_json: bool) -> None:
        """Print the run summary, each failure's reason, and where the logs are."""
        items = {item.seq: item for item in summary.plan.items}
        if as_json:
            rows = [
                {
                    "seq": r.seq,
                    "id": items[r.seq].package.id,
                    "status": str(r.status),
                    "exitCode": r.exit_code,
                    "meaning": None if r.exit_code is None else ExitCodes.explain(r.exit_code),
                    "message": r.message,
                    "output": r.output,
                    "rebootRequired": r.reboot_required,
                    "wingetCommand": WingetCommand.text(items[r.seq]),
                    "log": summary.item_logs.get(r.seq),
                    "wingetLog": r.winget_log,
                    "installerLog": r.installer_log,
                }
                for r in summary.results.values()
            ]
            body = {"results": rows, "warnings": summary.warnings, "logFolder": summary.log_dir}
            self._out.write(json.dumps(body, indent=2) + "\n")
            return
        done = summary.count(ItemStatus.SUCCEEDED)
        failed = summary.count(ItemStatus.FAILED)
        skipped = summary.count(ItemStatus.SKIPPED)
        self._say(f"Done: {done} succeeded, {failed} failed, {skipped} skipped.")
        for result in summary.results.values():
            if result.status is not ItemStatus.SUCCEEDED:
                self._show_problem(items[result.seq], result, summary.item_logs.get(result.seq))
        for warning in summary.warnings:
            self._say(f"Warning: {warning}")
        if summary.reboot_required:
            self._say("Restart Windows to finish some changes.")
        if summary.log_dir is not None:
            self._say(f"Logs: {summary.log_dir}")

    def _show_problem(self, item: PlanItem, result: ItemResult, log: str | None) -> None:
        """Print why one item failed or was skipped, and how to retry it by hand."""
        self._say(f"{result.status}: {item.package.id}: {DisplayText.clean(result.message)}")
        meaning = None if result.exit_code is None else ExitCodes.explain(result.exit_code)
        if meaning is not None:
            self._say(f"  meaning: {meaning}")
        if log is not None:
            self._say(f"  log: {log}")
        self._say(f"  run it yourself: {WingetCommand.text(item)}")

    def _say(self, text: str, *, error: bool = False) -> None:
        """Write one line to stdout or stderr."""
        (self._err if error else self._out).write(text + "\n")


class TableWriter:
    """Plain aligned columns for terminal output."""

    @staticmethod
    def write(out: TextIO, header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
        """Write ``rows`` under ``header`` with columns padded to fit."""
        clean = [[DisplayText.cell(cell, limit=60) for cell in row] for row in rows]
        widths = [len(h) for h in header]
        for row in clean:
            widths = [max(w, len(cell)) for w, cell in zip(widths, row, strict=True)]
        lines = [header, ["-" * w for w in widths], *clean]
        for row in lines:
            out.write("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())
            out.write("\n")
