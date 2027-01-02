"""Run logs on disk: one file per run, all in one folder (ADR-0037, ADR-0041, ADR-0045)."""

from __future__ import annotations

import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, TextIO

from wingbay.packages import Action
from wingbay.planning import Plan, PlanItem, Route
from wingbay.runs.core.models import ItemResult, ItemStatus, RunSummary
from wingbay.runs.core.run_log import RunLog
from wingbay.shared import DisplayText, ExitCodes

logger = logging.getLogger(__name__)

# A run's own log, ``<run>.log``, and its installers' logs, ``<run>.<seq>-<id>.installer.log``.
RUN_FILE: Final = re.compile(r"^(?P<run>\d{8}-\d{6}(?:-\d+)?)\.(?:\d+-.+\.installer\.)?log$")
# Older versions gave each run a folder; pruning still removes those.
OLD_RUN_FOLDER: Final = re.compile(r"^(?P<run>\d{8}-\d{6}(?:-\d+)?)$")
KEEP_RUNS: Final = 30
UNSAFE_NAME: Final = re.compile(r"[^A-Za-z0-9._-]+")


class FileJournal:
    """RunJournal adapter: plain UTF-8 text files under the logs folder.

    Each run gets ``<YYYYMMDD-HHMMSS>.log``: the plan, then everything about
    each item, marked ``[<seq> <name>]``. Logs that other programs write stay
    their own files, and the run log names them: ``<run>.<seq>-<id>.installer.log``
    beside it for installers that take a log path, and WinGet's diagnostic log in
    its DiagOutputDir. Only the newest runs are kept.
    """

    def __init__(
        self, logs_dir: Path, *, keep: int = KEEP_RUNS, now: datetime | None = None
    ) -> None:
        self._root = logs_dir
        self._keep = keep
        self._now = now or datetime.now(tz=UTC).astimezone()
        self._path: Path | None = None
        self._run: TextIO | None = None
        # Where each started item's installer writes its own log.
        self._installers: dict[int, Path] = {}
        # Each item's name, for the mark on its lines.
        self._titles: dict[int, str] = {}
        # Items whose output was written line by line as it arrived.
        self._streamed: set[int] = set()

    @property
    def path(self) -> str | None:
        """This run's log file, or None before it begins or when it could not be created."""
        return str(self._path) if self._path is not None else None

    def begin(self, plan: Plan) -> None:
        """Create the run log and write what will run."""
        self._titles = {item.seq: item.title for item in plan.items}
        self._run = self._create()
        if self._run is None:
            return
        steps = "1 step" if len(plan) == 1 else f"{len(plan)} steps"
        self._write_run(f"Wingbay run: {steps}")
        for item in plan.items:
            self._write_run(f"  [{item.seq}] {self._title(item)}")
        self._prune()

    def started(self, item: PlanItem, command: str) -> None:
        """Write what is about to run."""
        if self._path is None:
            return
        name = f"{self._path.stem}.{item.seq:03d}-{self._safe(item.package.id)}.installer.log"
        self._installers[item.seq] = self._root / name
        who = "administrator" if item.route is Route.ADMIN else "the current user"
        how = f"Not run: {item.why}" if item.decision.blocked else f"Runs as {who}: {item.why}"
        self._write_item(item.seq, [self._title(item), how, f"Command: {command}"])

    def line(self, seq: int, text: str) -> None:
        """Add one output line for item ``seq``."""
        self._streamed.add(seq)
        self._write_item(seq, [DisplayText.clean(text, limit=4000)])

    def installer_log(self, seq: int) -> str | None:
        """The path an installer that takes a log path writes to for item ``seq``."""
        path = self._installers.get(seq)
        return str(path) if path is not None else None

    def item_log(self, seq: int) -> str | None:
        """The run log's path, once item ``seq`` started."""
        return self.path if seq in self._installers else None

    def keep_installer_log(self, seq: int, path: str) -> str:
        """Copy an installer log beside the run log; the copy's path."""
        target = self.installer_log(seq)
        if target is None:
            return path
        try:
            shutil.copy2(path, target)
        except OSError as err:
            logger.warning("Cannot copy installer log %s: %s", path, err)
            return path
        return target

    def finished(self, item: PlanItem, result: ItemResult) -> None:
        """Write the result, what it means, and where WinGet's log is."""
        lines = [f"Result: {str(result.status).capitalize()}"]
        if result.message:
            lines.append(f"Detail: {DisplayText.clean(result.message)}")
        if result.exit_code is not None and result.exit_code != 0:
            lines.append(f"Code: {ExitCodes.describe(result.exit_code)}")
            if (meaning := ExitCodes.explain(result.exit_code)) is not None:
                lines.append(f"Meaning: {meaning}")
        if result.reboot_required:
            lines.append("Restart Windows to finish")
        if result.output and item.seq not in self._streamed:
            lines += ["Output:", DisplayText.clean(result.output, limit=64_000)]
        if result.winget_log is not None and Path(result.winget_log).is_file():
            lines.append(f"WinGet log file: {result.winget_log}")
        if result.installer_log is not None and Path(result.installer_log).is_file():
            lines.append(f"Installer log file: {result.installer_log}")
        self._write_item(item.seq, lines)

    def end(self, summary: RunSummary) -> None:
        """Write the totals and close the run log."""
        counts = ", ".join(
            f"{summary.count(status)} {status}"
            for status in (ItemStatus.SUCCEEDED, ItemStatus.FAILED, ItemStatus.SKIPPED)
        )
        self._write_run(f"Run finished: {counts}{'; stopped early' if summary.cancelled else ''}")
        if self._run is not None:
            self._run.close()
            self._run = None

    # Internals

    def _create(self) -> TextIO | None:
        """Create this run's log file; a clash gets a numeric suffix."""
        stamp = self._now.strftime("%Y%m%d-%H%M%S")
        for attempt in range(100):
            name = stamp if attempt == 0 else f"{stamp}-{attempt}"
            path = self._root / f"{name}.log"
            try:
                self._root.mkdir(parents=True, exist_ok=True)
                file = path.open("x", encoding="utf-8")
            except FileExistsError:
                if path.exists():
                    continue
                logger.warning("Cannot create the logs folder %s", self._root)
                return None
            except OSError as err:
                logger.warning("Cannot create the run log %s: %s", path, err)
                return None
            self._path = path
            return file
        return None

    def _write_item(self, seq: int, lines: list[str]) -> None:
        """Append lines marked with the item's number and name, one mark per physical line."""
        for text in lines:
            for line in RunLog.mark(seq, self._titles.get(seq, ""), text):
                self._write_run(line)

    def _write_run(self, text: str) -> None:
        """Append one timestamped line to the run log."""
        if self._run is None:
            return
        try:
            self._run.write(f"{self._stamp()} {text}\n")
            self._run.flush()
        except OSError as err:
            logger.warning("Cannot write the run log: %s", err)

    def _prune(self) -> None:
        """Delete the files of the oldest runs beyond the ones to keep."""
        runs: dict[str, list[Path]] = {}
        try:
            for path in self._root.iterdir():
                pattern = OLD_RUN_FOLDER if path.is_dir() else RUN_FILE
                if (match := pattern.match(path.name)) is not None:
                    runs.setdefault(match["run"], []).append(path)
        except OSError:
            return
        # The current run always stays, even when the clock went backwards.
        if self._path is not None:
            runs.pop(self._path.stem, None)
        for name in sorted(runs)[: max(0, len(runs) - (self._keep - 1))]:
            for path in runs[name]:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                    continue
                try:
                    path.unlink(missing_ok=True)
                except OSError as err:
                    logger.info("Cannot delete the old log %s: %s", path, err)

    @staticmethod
    def _title(item: PlanItem) -> str:
        """The step in words, such as ``Upgrade Contoso Tool (Contoso.Tool) to 2.0``."""
        text = f"{item.action.label} {item.package.name} ({item.package.id})"
        if item.target_version is None:
            return text
        return f"{text} {'to ' if item.action is Action.UPGRADE else ''}{item.target_version}"

    @staticmethod
    def _stamp() -> str:
        """The local time of day, for log lines."""
        return datetime.now(tz=UTC).astimezone().strftime("%H:%M:%S")

    @staticmethod
    def _safe(name: str) -> str:
        """A file-name-safe form of a package id."""
        return UNSAFE_NAME.sub("_", name)[:80] or "item"
