"""Command-line interface: argument parsing, confirmation, output, and exit codes."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import signal
import sys
import threading
from collections.abc import Callable, Generator, Iterable, Sequence
from dataclasses import asdict, dataclass
from enum import IntEnum
from pathlib import Path
from types import FrameType
from typing import TextIO, override

from wingbay import VERSION, labels, messages
from wingbay.broker import BrokerAdmin
from wingbay.history import COLUMNS as HISTORY_COLUMNS
from wingbay.packages import Action, Package
from wingbay.planning import PlanError, PlanItem, Request, Route, Selection, WingetCommand
from wingbay.runs import (
    BrokerProblem,
    BrokerRecovery,
    BrokerState,
    CancelToken,
    ItemResult,
    ItemStatus,
    PackageService,
    Progress,
    Proposal,
    Retry,
    RunLog,
    RunSummary,
)
from wingbay.self_upgrade import Terminal
from wingbay.shared import AppError, DisplayText, ExitCodes

logger = logging.getLogger(__name__)


class ExitCode(IntEnum):
    """Process exit codes; documented in the README."""

    OK = 0
    ERROR = 1
    USAGE = 2
    ITEMS_FAILED = 3
    NEEDS_CONFIRMATION = 4
    INTERRUPTED = 130


@dataclass(frozen=True, slots=True)
class Check:
    """One doctor result."""

    name: str
    ok: bool
    detail: str
    # Worth knowing but not a failure; doctor still passes.
    warn: bool = False


@dataclass(frozen=True, slots=True)
class Location:
    """One file or folder Wingbay uses, for ``wingbay config path``."""

    name: str
    path: Path


class CliText:
    """Casing for values the CLI shows people; JSON output keeps the raw values."""

    MINOR: frozenset[str] = frozenset(
        {
            "a",
            "an",
            "and",
            "as",
            "at",
            "but",
            "by",
            "for",
            "from",
            "in",
            "into",
            "nor",
            "of",
            "on",
            "or",
            "per",
            "the",
            "to",
            "via",
            "with",
        }
    )

    @classmethod
    def value(cls, text: object) -> str:
        """A product-defined value in Title Case: ``not installed`` becomes ``Not Installed``."""
        words = str(text).split(" ")
        last = len(words) - 1
        return " ".join(
            word if (0 < i < last and word in cls.MINOR) else word[:1].upper() + word[1:]
            for i, word in enumerate(words)
        )

    @staticmethod
    def sentence(text: object) -> str:
        """A hint or reason in sentence case: the first letter capitalized."""
        value = str(text)
        return value[:1].upper() + value[1:]


class HelpFormatter(argparse.HelpFormatter):
    """Argparse help with Title Case headings and a capitalized usage label."""

    @override
    def add_usage(
        self,
        usage: str | None,
        actions: Iterable[argparse.Action],
        groups: Iterable[argparse._MutuallyExclusiveGroup],
        prefix: str | None = None,
    ) -> None:
        super().add_usage(usage, actions, groups, "Usage: " if prefix is None else prefix)


class Parser:
    """Build the argument parser."""

    @staticmethod
    def build() -> argparse.ArgumentParser:
        """Return the parser for ``wingbay`` and ``wgb``."""
        parser = Parser._parser(
            prog="wingbay",
            description="Bulk WinGet install, upgrade, and uninstall. "
            "Run without a command for the interactive view.",
        )
        parser.add_argument(
            "--version",
            action="version",
            version=f"wingbay {VERSION}",
            help="Show the version and exit.",
        )
        parser.add_argument(
            "--demo",
            action="store_true",
            help="Use synthetic packages; nothing on this PC changes.",
        )
        parser.add_argument("--config", metavar="PATH", help="Settings file to use.")
        parser.add_argument(
            "--log-level",
            choices=["debug", "info", "warning", "error"],
            default="warning",
            help="Diagnostics on stderr (default: warning).",
        )
        commands = parser.add_subparsers(dest="command", metavar="COMMAND", title="Commands")

        def command(name: str, text: str) -> argparse.ArgumentParser:
            return commands.add_parser(
                name,
                help=text,
                description=text,
                formatter_class=HelpFormatter,
                add_help=False,
            )

        listing = Parser._titled(command("list", "List installed packages."))
        listing.add_argument(
            "--upgradable", action="store_true", help="Only packages with updates."
        )
        listing.add_argument("--json", action="store_true", help="Print JSON.")

        search = Parser._titled(command("search", "Search the configured sources."))
        search.add_argument("query", help="Text to match against names and IDs.")
        search.add_argument("--json", action="store_true", help="Print JSON.")

        for name, verb in (("upgrade", "Upgrade"), ("install", "Install")):
            run = Parser._titled(command(name, f"{verb} packages by exact ID."))
            run.add_argument("ids", nargs="*", metavar="ID", help="Exact package IDs.")
            if name == "upgrade":
                run.add_argument(
                    "--all",
                    action="store_true",
                    help="Every upgradable, unpinned package.",
                )
            Parser._run_options(run)

        uninstall = Parser._titled(command("uninstall", "Uninstall packages by exact ID."))
        uninstall.add_argument("ids", nargs="+", metavar="ID", help="Exact package IDs.")
        uninstall.add_argument(
            "--confirm-uninstall",
            action="store_true",
            help="Required: confirm that these packages will be removed.",
        )
        uninstall.add_argument(
            "--version",
            action="append",
            dest="versions",
            metavar="VERSION",
            help="The installed version to remove, when one package has several. Repeat it "
            "to remove more.",
        )
        Parser._run_options(uninstall)

        broker = Parser._titled(command("broker", "Manage the optional elevated broker."))
        broker.add_argument(
            "action",
            choices=["status", "install", "uninstall"],
            help="Show its status, install it, or uninstall it.",
        )

        Parser._titled(command("doctor", "Check WinGet, the module, and the broker."))

        history = Parser._titled(command("history", "Show the changes Wingbay made, newest first."))
        history.add_argument(
            "filter", nargs="*", help="Words to match: package, action, or result."
        )
        history.add_argument(
            "--limit", "-n", type=int, default=50, help="Show at most this many (0 for all)."
        )
        history.add_argument("--json", action="store_true", help="Print JSON lines.")

        Parser._titled(
            command(
                "self-upgrade",
                "Upgrade Wingbay itself, once every other Wingbay window has closed.",
            )
        )

        config = Parser._titled(command("config", "Show where Wingbay keeps its files."))
        config.add_argument("action", choices=["path"], help="Print the file locations.")
        config.add_argument("--json", action="store_true", help="Print JSON.")
        return parser

    @staticmethod
    def _parser(prog: str, description: str) -> argparse.ArgumentParser:
        """A parser with Title Case section headings and a sentence-case help option."""
        return Parser._titled(
            argparse.ArgumentParser(
                prog=prog, description=description, formatter_class=HelpFormatter, add_help=False
            )
        )

    @staticmethod
    def _titled(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        """Give ``parser`` Title Case section headings and its help option."""
        parser._positionals.title = "Arguments"
        parser._optionals.title = "Options"
        parser.add_argument("-h", "--help", action="help", help="Show this help and exit.")
        return parser

    @staticmethod
    def _run_options(command: argparse.ArgumentParser) -> None:
        """Options shared by commands that change packages."""
        command.add_argument("--yes", "-y", action="store_true", help="Do not ask to confirm.")
        command.add_argument(
            "--dry-run", action="store_true", help="Show the plan and change nothing."
        )
        command.add_argument("--json", action="store_true", help="Print JSON.")
        command.add_argument(
            "--print-winget-commands",
            action="store_true",
            help="Print the plain 'winget' command for each item, to run it yourself.",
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
        self_upgrade: Callable[[Terminal], bool] | None = None,
    ) -> None:
        self._service = service
        self._self_upgrade = self_upgrade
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
            "history": self._history,
            "config": self._config,
            "self-upgrade": lambda _: self._upgrade_self(),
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
            hint = " To upgrade Wingbay itself, run: wgb self-upgrade"
            hint = hint if action is Action.UPGRADE else ""
            self._say(f"Nothing to do.{hint}")
            return ExitCode.OK
        proposal = self._service.propose(requests)
        overrides = {item.package.id: Route.USER for item in proposal.plan.needs_choice}
        if overrides:
            proposal = self._service.propose(requests, overrides)
        proposal = self._versions_chosen(proposal, getattr(args, "versions", None) or [])
        # A JSON run keeps stdout for the summary, so the plan goes to stderr.
        self._show_plan(proposal, as_json=args.json and args.dry_run,
                        to_err=args.json and not args.dry_run)  # fmt: skip
        if args.print_winget_commands and not args.json:
            self._show_commands(proposal, to_err=not args.dry_run)
        if args.dry_run:
            return ExitCode.OK
        if proposal.several:
            package_id, found = next(iter(proposal.several.items()))
            msg = (
                f"{package_id} has {len(found)} versions installed ({', '.join(found)}). "
                "Uninstall it on its own, with --version for each one to remove."
            )
            raise PlanError(msg)
        self._confirm(proposal, args)
        cancel = CancelToken()
        with self._interrupting(cancel):
            summary = self._service.run_queue(
                proposal, self._progress(proposal, args.json), cancel, lost=self._broker_lost
            )
        self._show_summary(summary, as_json=args.json)
        if cancel.is_interrupted:
            return ExitCode.INTERRUPTED
        return ExitCode.OK if summary.all_succeeded else ExitCode.ITEMS_FAILED

    def _broker(self, action: str) -> ExitCode:
        if self._broker_admin is None:
            self._say("The elevated broker is not available on this system.", error=True)
            return ExitCode.ERROR
        if action == "install":
            self._say("Installing the broker; Windows will ask for administrator approval.")
            # An update adds no new risk, so only a first install states it.
            if self._broker_admin.state() is BrokerState.NOT_INSTALLED:
                self._say(
                    "Installers the broker starts run as administrator and can change anything."
                )
            self._broker_admin.install()
        elif action == "uninstall":
            self._say("Removing the broker; Windows will ask for administrator approval.")
            self._broker_admin.uninstall()
        self._say(f"{labels.CLI_BROKER}: {CliText.value(self._broker_admin.state())}")
        return ExitCode.OK

    def _upgrade_self(self) -> ExitCode:
        if self._self_upgrade is None:
            self._say("This copy of Wingbay cannot upgrade itself.", error=True)
            return ExitCode.ERROR
        ok = self._self_upgrade(StreamTerminal(self._out, self._err, self._stdin))
        return ExitCode.OK if ok else ExitCode.ERROR

    def _history(self, args: argparse.Namespace) -> ExitCode:
        text = " ".join(args.filter)
        entries = [entry for entry in self._service.history() if entry.matches(text)]
        if args.limit > 0:
            entries = entries[: args.limit]
        if args.json:
            for entry in entries:
                self._out.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
            return ExitCode.OK
        if not entries:
            self._say("No history yet." if not text else "Nothing in the history matches.")
            return ExitCode.OK
        TableWriter.write(self._out, HISTORY_COLUMNS, [entry.cells() for entry in entries])
        return ExitCode.OK

    def _check(self) -> ExitCode:
        checks = self._doctor() if self._doctor is not None else []
        for check in checks:
            mark = "FAIL" if not check.ok else "WARN" if check.warn else "OK  "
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
            labels.PATH_COLUMNS,
            [
                (CliText.value(loc.name), str(loc.path), "Yes" if loc.path.exists() else "No")
                for loc in locations
            ],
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

    def _versions_chosen(self, proposal: Proposal, versions: list[str]) -> Proposal:
        """``proposal`` for the installed versions named with ``--version``, if any.

        Raises:
            PlanError: If there is more than one package, or a version is not installed.
        """
        if not versions:
            return proposal
        if len(proposal.requests) != 1:
            msg = "Give one package id with --version"
            raise PlanError(msg)
        package = proposal.requests[0].package
        if proposal.several:
            return self._service.choose_versions(proposal, {package.id: versions})
        if set(versions) != {package.installed_version}:
            msg = f"The installed version of {package.id} is {package.installed_version}"
            raise PlanError(msg)
        return proposal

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
        notice = self._service.needs_notice()
        if notice:
            # Once, on stderr, so a JSON run's stdout stays clean (UX-41).
            for line in (*messages.NOTICE_LINES, messages.NOTICE_CLI_YES):
                self._say(line, error=True)
        if args.yes:
            if notice and not self._service.accept_notice():
                self._say(messages.NOTICE_NOT_SAVED, error=True)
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
        if notice and not self._service.accept_notice():
            self._say(messages.NOTICE_NOT_SAVED, error=True)
        if not self._service.acknowledge(proposal.risks):
            self._say(messages.RISK_NOT_SAVED, error=True)

    @contextlib.contextmanager
    def _interrupting(self, cancel: CancelToken) -> Generator[None]:
        """Have the first Ctrl+C end the current WinGet command; the second one quits.

        WinGet has no console of its own here, so Ctrl+C never reaches it directly.
        """

        def interrupt(_signal: int, _frame: FrameType | None) -> None:
            signal.signal(signal.SIGINT, signal.default_int_handler)
            cancel.interrupt()
            self._say(messages.CLI_INTERRUPTED, error=True)

        if threading.current_thread() is not threading.main_thread():
            yield  # only the main thread can handle signals
            return
        previous = signal.signal(signal.SIGINT, interrupt)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, previous)

    def _broker_lost(self, problem: BrokerProblem, steps: int) -> BrokerRecovery:
        """Ask what to do now that the broker stopped; without a terminal, stop the run."""
        self._say(messages.BROKER_LOST.format(reason=problem.reason, steps=steps), error=True)
        if not self._stdin.isatty():
            self._say("Not a terminal, so the run stops here.", error=True)
            return BrokerRecovery.STOP
        self._say(messages.BROKER_LOST_CHOICES, error=True)
        choices = {
            "r": BrokerRecovery.RESTART,
            "o": BrokerRecovery.ONE_BY_ONE,
            "s": BrokerRecovery.STOP,
        }
        while True:
            self._err.write("[r]estart the broker, prompt for each [o]ne, or [s]top? ")
            self._err.flush()
            line = self._stdin.readline()
            if not line:
                return BrokerRecovery.STOP
            if (choice := choices.get(line.strip().lower()[:1])) is not None:
                return choice

    def _progress(self, proposal: Proposal, quiet: bool) -> Callable[[Progress], None]:  # noqa: FBT001 - one private caller passes the --quiet flag
        """Return a progress sink that prints final item states."""
        names = {item.seq: RunLog.name(item.title) for item in proposal.plan.items}

        def show(progress: Progress) -> None:
            if quiet or not progress.status.is_final:
                return
            detail = f" - {DisplayText.clean(progress.detail)}" if progress.detail else ""
            self._say(f"[{names[progress.seq]}] {CliText.value(progress.status)}{detail}")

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
        TableWriter.write(self._out, labels.LIST_COLUMNS, rows_text)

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
                    "note": i.note,
                    "needs": list(i.needs),
                    "wingetCommand": WingetCommand.text(i),
                }
                for i in plan.items
            ]
            body = {"items": rows, "prompts": proposal.expected_prompts}
            self._out.write(json.dumps(body, indent=2) + "\n")
            return
        rows_text = [
            (str(i.seq), CliText.value(i.action), i.package.id, i.target_version or "",
             CliText.value(i.route), CliText.sentence(i.why))
            for i in plan.items
        ]  # fmt: skip
        out = self._err if to_err else self._out
        TableWriter.write(out, labels.PLAN_COLUMNS, rows_text)
        for warning in proposal.warnings:
            self._say(f"Warning: {warning}", error=to_err)
        for note in proposal.notes:
            self._say(f"Note: {note}", error=to_err)
        if proposal.needs_fallback and (problem := proposal.broker_problem) is not None:
            why = messages.BROKER_PROBLEM.format(reason=problem.reason)
            self._say(f"Warning: {why} {problem.fix}".rstrip(), error=to_err)
        self._show_risks(proposal, to_err=to_err)
        self._say(labels.CLI_PROMPTS.format(prompts=proposal.expected_prompts), error=to_err)

    def _show_risks(self, proposal: Proposal, *, to_err: bool) -> None:
        """Explain each risky WinGet setting the user has not accepted yet (ADR-0018)."""
        if not proposal.risks:
            return
        for risk in proposal.risks:
            line = messages.RISK_ON.format(name=risk.name, allows=risk.allows, flag=risk.flag)
            self._say(f"Notice: {line} {messages.RISK_SAFE}", error=to_err)
            self._say(f"  {' '.join(risk.fix.split())}", error=to_err)
        self._say(messages.RISK_CLI_ONCE, error=to_err)

    def _show_commands(self, proposal: Proposal, *, to_err: bool) -> None:
        """Print the plain winget command for each item."""
        self._say(messages.CLI_COMMANDS, error=to_err)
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
                    "oldVersionRemoved": r.old_removed,
                    "wingetCommand": WingetCommand.text(items[r.seq]),
                    "log": summary.item_logs.get(r.seq),
                    "wingetLog": r.winget_log,
                    "installerLog": r.installer_log,
                }
                for r in summary.results.values()
            ]
            body = {
                "results": rows,
                "warnings": summary.warnings,
                "runLog": summary.log_path,
                "logFolder": None
                if summary.log_path is None
                else str(Path(summary.log_path).parent),
            }
            self._out.write(json.dumps(body, indent=2) + "\n")
            return
        done = summary.count(ItemStatus.SUCCEEDED)
        failed = summary.count(ItemStatus.FAILED)
        skipped = summary.count(ItemStatus.SKIPPED)
        self._say(labels.CLI_DONE.format(done=done, failed=failed, skipped=skipped))
        for result in summary.results.values():
            if result.status is not ItemStatus.SUCCEEDED:
                self._show_problem(items[result.seq], result, summary.item_logs.get(result.seq))
        for warning in summary.warnings:
            self._say(f"Warning: {warning}")
        if summary.reboot_required:
            self._say("Restart Windows to finish some changes.")
        if summary.log_path is not None:
            self._say(f"{labels.CLI_RUN_LOG}: {summary.log_path}")

    def _show_problem(self, item: PlanItem, result: ItemResult, log: str | None) -> None:
        """Print why one item failed or was skipped, and how to retry it by hand."""
        status = CliText.value(result.status)
        self._say(f"{status}: {item.package.id}: {DisplayText.clean(result.message)}")
        meaning = None if result.exit_code is None else ExitCodes.explain(result.exit_code)
        if meaning is not None:
            self._say(f"  {labels.CLI_MEANING}: {meaning}")
        if log is not None:
            self._say(f"  {labels.CLI_LOG}: {log}")
        command = WingetCommand.text(Retry.item(item, result))
        self._say(f"  {labels.CLI_RUN_IT}: {command}")

    def _say(self, text: str, *, error: bool = False) -> None:
        """Write one line to stdout or stderr."""
        (self._err if error else self._out).write(text + "\n")


class StreamTerminal:
    """The terminal a long command talks to (``Terminal``).

    Each line is flushed, so it keeps its place among the output of the programs
    the command runs.
    """

    def __init__(self, out: TextIO, err: TextIO, stdin: TextIO) -> None:
        self._out = out
        self._err = err
        self._stdin = stdin

    def say(self, text: str, *, error: bool = False) -> None:
        """Print one line, on stderr when ``error``."""
        stream = self._err if error else self._out
        stream.write(text + "\n")
        stream.flush()

    def ask(self, question: str) -> bool | None:
        """Ask a yes/no question that Enter answers with yes; None without a terminal."""
        if not self._stdin.isatty():
            return None
        self._out.write(f"{question} [Y/n] ")
        self._out.flush()
        line = self._stdin.readline()
        # An empty read is the end of input, not Enter.
        return bool(line) and line.strip().casefold() in {"", "y", "yes"}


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


class ConfirmationRequiredError(AppError):
    """A destructive or unattended run was not confirmed."""
