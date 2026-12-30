"""What a running installer's own log says it is doing, and how the run shows it."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.builders import item, package
from wingbay.planning import Plan
from wingbay.runs import FileJournal, InstallerTail, ItemRelay, ItemStatus, Progress
from wingbay.runs.core.executor import Executor
from wingbay.runs.core.models import Echo

SCAN = "Action start 10:00:01: InstallValidate."
SCANNED = "Action ended 10:06:17: InstallValidate. Return value 1."
WHOLE = "Action start 10:00:00: INSTALL."
REMOVAL = "Action start 10:00:01: RemoveExistingProducts."


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Log:
    """An installer log written line by line, as Windows Installer writes it."""

    def __init__(self, path: Path, encoding: str = "utf-16-le") -> None:
        self.path = path
        self.encoding = encoding
        path.write_bytes(b"\xff\xfe" if encoding == "utf-16-le" else b"")

    def add(self, *lines: str) -> None:
        with self.path.open("ab") as handle:
            handle.write("".join(f"{line}\r\n" for line in lines).encode(self.encoding))


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def log(tmp_path: Path) -> Log:
    return Log(tmp_path / "msi.log")


@pytest.fixture
def tail(log: Log, clock: Clock) -> InstallerTail:
    return InstallerTail(lambda: str(log.path), clock)


def test_the_open_action_is_the_current_step_with_its_time(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    log.add(WHOLE, SCAN)
    tail.read()
    clock.now = 190.0

    assert tail.words == "checking which files are in use"
    assert tail.status() == "checking which files are in use for 3m10s"


def test_a_long_step_leaves_a_line_when_it_ends(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    log.add(WHOLE, SCAN)
    tail.read()
    clock.now = 376.0
    log.add(SCANNED)

    assert tail.read() == [
        "Installer step took 6m16s: checking which files are in use (InstallValidate)"
    ]
    assert tail.words is None


def test_a_step_under_fifteen_seconds_leaves_no_line(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    log.add(WHOLE, SCAN)
    tail.read()
    clock.now = 14.9
    log.add(SCANNED)

    assert tail.read() == []


@pytest.mark.parametrize(
    ("removal_ends", "lines"),
    [
        (379.0, []),
        (400.0, ["Installer step took 6m40s: removing the old version (RemoveExistingProducts)"]),
    ],
)
def test_a_step_leaves_no_line_when_one_inside_it_explains_its_time(
    log: Log, tail: InstallerTail, clock: Clock, removal_ends: float, lines: list[str]
) -> None:
    log.add(REMOVAL, WHOLE, SCAN)
    tail.read()
    clock.now = 376.0
    log.add(SCANNED, "Action ended 10:06:18: INSTALL. Return value 1.")
    inner = tail.read()
    clock.now = removal_ends
    log.add("Action ended 10:06:20: RemoveExistingProducts. Return value 1.")

    assert len(inner) == 1
    assert tail.read() == lines


def test_a_long_step_of_the_package_is_named_once(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    log.add("Action start 10:00:01: ContosoSetup.")
    tail.read()
    clock.now = 20.0
    log.add("Action ended 10:00:21: ContosoSetup. Return value 1.")

    assert tail.read() == ["Installer step took 20s: running a step of its own (ContosoSetup)"]


def test_steps_inside_the_old_versions_removal_say_so(log: Log, tail: InstallerTail) -> None:
    log.add(WHOLE, REMOVAL, WHOLE, SCAN)
    tail.read()

    assert tail.words == "removing the old version, checking which files are in use"

    log.add(SCANNED)
    tail.read()
    assert tail.words == "removing the old version"


def test_an_action_of_the_package_goes_by_its_name(log: Log, tail: InstallerTail) -> None:
    log.add("Action start 10:00:01: ContosoSetup.")
    tail.read()

    assert tail.words == "running a step of its own (ContosoSetup)"


def test_an_ending_closes_actions_left_open_inside_it(log: Log, tail: InstallerTail) -> None:
    log.add(REMOVAL, SCAN, "Action ended 10:00:09: RemoveExistingProducts. Return value 1.")
    tail.read()

    assert tail.words is None


def test_an_ending_without_a_start_changes_nothing(log: Log, tail: InstallerTail) -> None:
    log.add(SCAN, "Action ended 10:00:09: CostFinalize. Return value 1.")
    tail.read()

    assert tail.words == "checking which files are in use"


def test_programs_holding_files_are_named_once(log: Log, tail: InstallerTail) -> None:
    held = (
        "Info 1603.The file C:\\fake\\contoso.exe is being held in use by the following process: "
        "Name: contoso, Id: {pid}, Window Title: '(not determined yet)'.  Close it and retry."
    )
    log.add(held.format(pid=10), held.format(pid=11))

    assert tail.read() == ["Installer log: files in use by contoso"]


def test_a_line_and_a_character_split_between_reads_are_joined(
    log: Log, tail: InstallerTail
) -> None:
    data = f"{SCAN}\r\n".encode("utf-16-le")
    for part in (data[:21], data[21:]):
        with log.path.open("ab") as handle:
            handle.write(part)
        tail.read()

    assert tail.words == "checking which files are in use"


def test_a_log_without_actions_tells_when_it_last_changed(tmp_path: Path, clock: Clock) -> None:
    log = Log(tmp_path / "setup.log", encoding="utf-8")
    tail = InstallerTail(lambda: str(log.path), clock)
    log.add("2026-01-01 10:00:00.000   Dest filename: C:\\fake\\contoso.exe")
    tail.read()

    assert tail.words is None
    clock.now = 4.9
    assert tail.status() == "its log is still growing"
    clock.now = 5.0
    assert tail.status() == "its log last changed 5s ago"


def test_without_a_log_there_is_nothing_to_say(tmp_path: Path) -> None:
    unknown = InstallerTail(lambda: None)
    unwritten = InstallerTail(lambda: str(tmp_path / "later.log"))

    assert (unknown.read(), unknown.words, unknown.status()) == ([], None, None)
    assert (unwritten.read(), unwritten.words, unwritten.status()) == ([], None, None)


def test_a_log_started_again_is_read_from_the_start(log: Log, tail: InstallerTail) -> None:
    log.add(WHOLE, REMOVAL, SCAN)
    tail.read()
    again = Log(log.path)
    again.add(SCAN)
    tail.read()

    assert tail.words == "checking which files are in use"


def test_the_run_shows_the_step_and_the_heartbeat_explains_it(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    events: list[Progress] = []
    relay = ItemRelay(
        1,
        events.append,
        installer=tail,
        clock=clock,
        processes=lambda: [("winget.exe", 9)],
    )
    relay.feed(b"Starting package install...\r\n")
    log.add(WHOLE, SCAN)
    relay.poll()
    clock.now = 16.0
    relay.poll()

    step = events[-2]
    assert (step.detail, step.echo) == ("Installer checking which files are in use", Echo.SCREEN)
    assert events[-1].output == (
        "Installer still running after 16s: checking which files are in use for 16s"
    )


def test_the_log_is_left_alone_until_the_installer_starts(log: Log, tail: InstallerTail) -> None:
    events: list[Progress] = []
    relay = ItemRelay(1, events.append, installer=tail)
    log.add(SCAN)

    relay.feed(b"Downloading https://example.invalid/a.msi\r\n")
    relay.poll()

    assert tail.words is None


def test_a_long_last_step_is_told_before_winget_reports_success(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    events: list[Progress] = []
    relay = ItemRelay(1, events.append, installer=tail, clock=clock)
    relay.feed(b"Starting package install...\r\n")
    log.add(SCAN)
    relay.poll()
    clock.now = 20.0
    log.add(SCANNED)
    relay.feed(b"Successfully installed\r\n")

    output = [event.output for event in events if event.output]
    assert output[-3:] == [
        "Installer step took 20s: checking which files are in use (InstallValidate)",
        "Installer took 20s",
        "Successfully installed",
    ]


def test_a_changed_step_puts_the_next_heartbeat_in_the_logs(
    log: Log, tail: InstallerTail, clock: Clock
) -> None:
    events: list[Progress] = []
    relay = ItemRelay(1, events.append, installer=tail, clock=clock)
    relay.feed(b"Starting package install...\r\n")
    log.add(SCAN)
    for clock.now in (15.0, 30.0):
        relay.poll()
    log.add(SCANNED, "Action start 10:06:17: InstallFiles.")
    clock.now = 45.0
    relay.poll()

    beats = [event.echo for event in events if event.output.startswith("Installer still")]
    assert beats == [Echo.ALL, Echo.SCREEN, Echo.ALL]


def test_step_changes_stay_out_of_the_logs_on_disk(tmp_path: Path) -> None:
    plan = Plan((item(1, pkg=package("Contoso.Widget")),))
    journal = FileJournal(tmp_path)
    journal.begin(plan)
    journal.started(plan.items[0], "winget upgrade")
    shown: list[Progress] = []
    sink = Executor._journaled(shown.append, journal)

    sink(Progress(1, ItemStatus.RUNNING, "Installer copying files", echo=Echo.SCREEN))
    sink(Progress(1, ItemStatus.RUNNING, "Installer running"))

    path = journal.item_log(1)
    assert path is not None
    text = Path(path).read_text(encoding="utf-8")
    assert len(shown) == 2
    assert "copying files" not in text
    assert "running: Installer running" in text
