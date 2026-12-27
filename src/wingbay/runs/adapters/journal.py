"""Run logs on disk: one folder per run, a run log, and one log per item."""

from __future__ import annotations

import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, TextIO

from wingbay.planning import Plan, PlanItem
from wingbay.runs.core.models import ItemResult, ItemStatus, RunSummary
from wingbay.shared import DisplayText, ExitCodes

logger = logging.getLogger(__name__)

RUN_FOLDER: Final = re.compile(r"^\d{8}-\d{6}(-\d+)?$")
KEEP_RUNS: Final = 30
UNSAFE_NAME: Final = re.compile(r"[^A-Za-z0-9._-]+")


class FileJournal:
    """RunJournal adapter: plain UTF-8 text files under the logs folder.

    Each run gets ``<logs>/<YYYYMMDD-HHMMSS>/`` with ``run.log``,
    ``<seq>-<id>.log`` per item, and ``<seq>-<id>.installer.log`` for
    installers that take a log path. WinGet's own diagnostic log stays in its
    DiagOutputDir; the item log names it. Only the newest runs are kept.
    """

    def __init__(
        self, logs_dir: Path, *, keep: int = KEEP_RUNS, now: datetime | None = None
    ) -> None:
        self._root = logs_dir
        self._keep = keep
        self._folder = self._create(now or datetime.now(tz=UTC).astimezone())
        self._run: TextIO | None = None
        self._items: dict[int, Path] = {}
        # Items whose output was written line by line as it arrived.
        self._streamed: set[int] = set()

    @property
    def folder(self) -> str | None:
        """This run's folder, or None when it could not be created."""
        return str(self._folder) if self._folder is not None else None

    def begin(self, plan: Plan) -> None:
        """Open the run log and write the plan."""
        if self._folder is None:
            return
        try:
            self._run = (self._folder / "run.log").open("a", encoding="utf-8")
        except OSError as err:
            logger.warning("Cannot write the run log: %s", err)
            return
        self._write_run(f"Wingbay run, {len(plan)} item(s)")
        for item in plan.items:
            self._write_run(
                f"  [{item.seq}] {item.action} {item.package.id} -> {item.route} ({item.why})"
            )
        self._prune()

    def started(self, item: PlanItem, command: str) -> None:
        """Create the item log with what is about to run."""
        if self._folder is None:
            return
        path = self._folder / f"{item.seq:03d}-{self._safe(item.package.id)}.log"
        self._items[item.seq] = path
        version = f" {item.target_version}" if item.target_version is not None else ""
        self._append(
            item.seq,
            [
                f"{item.action} {item.package.name} ({item.package.id}){version}",
                f"route: {item.route} ({item.decision.reason})",
                f"winget command: {command}",
                "",
            ],
        )
        self._write_run(f"[{item.seq}] started")

    def line(self, seq: int, text: str, *, run: bool = True) -> None:
        """Add one output line to the item log and, unless ``run`` is False, the run log."""
        clean = DisplayText.clean(text, limit=4000)
        self._streamed.add(seq)
        self._append(seq, [f"{self._stamp()} {clean}"])
        if run:
            self._write_run(f"[{seq}] {clean}")

    def installer_log(self, seq: int) -> str | None:
        """The path an installer that takes a log path writes to for item ``seq``."""
        path = self._items.get(seq)
        return str(path.with_suffix(".installer.log")) if path is not None else None

    def item_log(self, seq: int) -> str | None:
        """The item log path, once the item started."""
        path = self._items.get(seq)
        return str(path) if path is not None else None

    def keep_installer_log(self, seq: int, path: str) -> str:
        """Copy an installer log into the run folder beside the item log; the copy's path."""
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
        lines = ["", f"result: {result.status}"]
        if result.message:
            lines.append(f"detail: {DisplayText.clean(result.message)}")
        if result.exit_code is not None and result.exit_code != 0:
            lines.append(f"code: {ExitCodes.describe(result.exit_code)}")
            if (meaning := ExitCodes.explain(result.exit_code)) is not None:
                lines.append(f"meaning: {meaning}")
        if result.reboot_required:
            lines.append("restart: required to finish")
        if result.output and item.seq not in self._streamed:
            lines += ["", "output:", DisplayText.clean(result.output, limit=64_000)]
        if result.winget_log is not None and Path(result.winget_log).is_file():
            lines += ["", f"WinGet log: {result.winget_log}"]
        if result.installer_log is not None and Path(result.installer_log).is_file():
            lines.append(f"installer log: {result.installer_log}")
        self._append(item.seq, lines)
        self._write_run(f"[{item.seq}] {result.status} {DisplayText.cell(result.message)}".rstrip())

    def end(self, summary: RunSummary) -> None:
        """Write the totals and close the run log."""
        counts = ", ".join(
            f"{status}: {summary.count(status)}"
            for status in (ItemStatus.SUCCEEDED, ItemStatus.FAILED, ItemStatus.SKIPPED)
        )
        self._write_run(f"finished ({counts}){' - stopped early' if summary.cancelled else ''}")
        if self._run is not None:
            self._run.close()
            self._run = None

    # Internals

    def _create(self, now: datetime) -> Path | None:
        """Create a fresh run folder; a clash gets a numeric suffix."""
        stamp = now.strftime("%Y%m%d-%H%M%S")
        for attempt in range(100):
            folder = self._root / (stamp if attempt == 0 else f"{stamp}-{attempt}")
            try:
                folder.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                continue
            except OSError as err:
                logger.warning("Cannot create the log folder %s: %s", folder, err)
                return None
            return folder
        return None

    def _append(self, seq: int, lines: list[str]) -> None:
        """Append lines to the item log."""
        path = self._items.get(seq)
        if path is None:
            return
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.writelines(f"{line}\n" for line in lines)
        except OSError as err:
            logger.warning("Cannot write %s: %s", path, err)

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
        """Delete the oldest run folders beyond the ones to keep."""
        try:
            runs = sorted(
                p
                for p in self._root.iterdir()
                if p.is_dir() and RUN_FOLDER.match(p.name) and p != self._folder
            )
        except OSError:
            return
        # The current run always stays, even when the clock went backwards.
        for old in runs[: max(0, len(runs) - (self._keep - 1))]:
            shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _stamp() -> str:
        """The local time of day, for log lines."""
        return datetime.now(tz=UTC).astimezone().strftime("%H:%M:%S")

    @staticmethod
    def _safe(name: str) -> str:
        """A file-name-safe form of a package id."""
        return UNSAFE_NAME.sub("_", name)[:80] or "item"
