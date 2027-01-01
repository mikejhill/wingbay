"""CLI: commands, confirmation rules, JSON output, and exit codes (UX-03, UX-08, UX-12)."""

from __future__ import annotations

import io
import json
import signal
from pathlib import Path
from typing import override

import pytest

from wingbay import messages
from wingbay.__main__ import Application, Backends
from wingbay.cli import BrokerAdmin, Check, Cli, ExitCode, Parser, TableWriter
from wingbay.demo import (
    FakeBrokerGateway,
    FakeCatalog,
    FakeInstalled,
    FakeRunner,
    FakeSettingsProbe,
    FakeWorld,
    MemoryAcknowledgements,
    MemoryHistory,
)
from wingbay.packages import Action
from wingbay.planning import PlanItem, Request
from wingbay.risks import RiskySetting
from wingbay.runs import (
    INSTALLER_NOTICE,
    BrokerProblem,
    BrokerRecovery,
    BrokerState,
    CancelToken,
    ItemResult,
    PackageService,
    ProgressSink,
)
from wingbay.settings import AppPaths, Settings, SettingsLoader
from wingbay.tui.app import WingbayApp
from wingbay.tui.themes import DARK


class Terminal(io.StringIO):
    """A stdin that can claim to be a terminal."""

    def __init__(self, text: str = "", *, tty: bool = False) -> None:
        super().__init__(text)
        self._tty = tty

    @override
    def isatty(self) -> bool:
        return self._tty


class InterruptedRunner(FakeRunner):
    """A runner whose user presses Ctrl+C ``presses`` times while it works."""

    def __init__(self, world: FakeWorld, presses: int) -> None:
        super().__init__(world)
        self.presses = presses

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        for _ in range(self.presses):
            signal.raise_signal(signal.SIGINT)
        return super().run(item, progress, installer_log, cancel)


class Harness:
    """Run CLI commands against the fake backend and capture output."""

    def __init__(self, stdin: Terminal | None = None) -> None:
        self.world = FakeWorld.generate(40)
        self.gateway = FakeBrokerGateway(self.world)
        self.probe = FakeSettingsProbe()
        self.acknowledgements = MemoryAcknowledgements(INSTALLER_NOTICE)
        self.history = MemoryHistory()
        self.service = PackageService(
            FakeCatalog(self.world),
            FakeRunner(self.world),
            self.gateway,
            settings_probe=self.probe,
            acknowledgements=self.acknowledgements,
            history_store=self.history,
            installed_state=FakeInstalled(self.world),
        )
        self.out = io.StringIO()
        self.err = io.StringIO()
        self.admin_calls: list[str] = []
        self.broker_state = BrokerState.READY
        self.stdin = stdin or Terminal()

    def run(self, *argv: str) -> ExitCode:
        admin = BrokerAdmin(
            lambda: self.broker_state,
            lambda: self.admin_calls.append("install"),
            lambda: self.admin_calls.append("uninstall"),
        )
        cli = Cli(
            self.service,
            broker_admin=admin,
            doctor=lambda: [Check("module", ok=True, detail="1.28.240")],
            out=self.out,
            err=self.err,
            stdin=self.stdin,
        )
        return cli.run(Parser.build().parse_args(list(argv)))

    def upgradable(self) -> list[str]:
        return [
            e.package.id
            for e in self.world.installed.values()
            if e.package.is_upgradable and "Broken" not in e.package.id
        ]


def test_ctrl_c_ends_the_run_and_reports_every_step() -> None:
    cli = Harness()
    runner = InterruptedRunner(cli.world, presses=1)
    cli.service.runner = runner
    cli.service.broker = None
    before = signal.getsignal(signal.SIGINT)

    code = cli.run("upgrade", *cli.upgradable()[:2], "--yes")

    assert code is ExitCode.INTERRUPTED
    assert len(runner.ran) == 1, "nothing else started"
    assert messages.CLI_INTERRUPTED in cli.err.getvalue()
    assert [e.status for e in cli.history.saved] == ["failed", "skipped"]
    assert signal.getsignal(signal.SIGINT) is before


def test_a_second_ctrl_c_quits_at_once() -> None:
    cli = Harness()
    cli.service.runner = InterruptedRunner(cli.world, presses=2)
    cli.service.broker = None

    with pytest.raises(KeyboardInterrupt):
        cli.run("upgrade", cli.upgradable()[0], "--yes")


def test_list_prints_a_table() -> None:
    cli = Harness()

    assert cli.run("list") is ExitCode.OK
    header = cli.out.getvalue().splitlines()[0]
    assert header.split() == ["Name", "ID", "Installed", "Available", "Source"]


def test_list_upgradable_json() -> None:
    cli = Harness()

    cli.run("list", "--upgradable", "--json")

    rows = json.loads(cli.out.getvalue())
    assert rows
    assert all(r["available"] for r in rows)
    assert set(rows[0]) == {"id", "name", "installed", "available", "source", "pinned"}


def test_search_json() -> None:
    cli = Harness()

    cli.run("search", "Fabrikam", "--json")

    assert all("Fabrikam" in r["id"] for r in json.loads(cli.out.getvalue()))


def test_search_with_no_results() -> None:
    cli = Harness()

    cli.run("search", "zzzz-nothing")

    assert cli.out.getvalue() == "No packages.\n"


def test_upgrade_dry_run_changes_nothing() -> None:
    cli = Harness()
    target = cli.upgradable()[0]

    assert cli.run("upgrade", target, "--dry-run") is ExitCode.OK
    assert cli.world.installed[target].package.is_upgradable
    assert "UAC Prompts Expected" in cli.out.getvalue()


def test_upgrade_dry_run_json_plan() -> None:
    cli = Harness()

    cli.run("upgrade", cli.upgradable()[0], "--dry-run", "--json")

    body = json.loads(cli.out.getvalue())
    assert set(body) == {"items", "prompts"}
    assert body["items"][0]["action"] == "upgrade"


def test_unattended_runs_need_yes() -> None:
    cli = Harness()

    assert cli.run("upgrade", cli.upgradable()[0]) is ExitCode.NEEDS_CONFIRMATION
    assert "--yes" in cli.err.getvalue()


def test_yes_runs_the_plan() -> None:
    cli = Harness()
    target = cli.upgradable()[0]

    assert cli.run("upgrade", target, "--yes") is ExitCode.OK
    assert not cli.world.installed[target].package.is_upgradable
    assert "Done: 1 Succeeded" in cli.out.getvalue()


def test_terminal_prompt_accepts_y() -> None:
    cli = Harness(Terminal("y\n", tty=True))

    assert cli.run("upgrade", cli.upgradable()[0]) is ExitCode.OK


def test_terminal_prompt_defaults_to_no() -> None:
    cli = Harness(Terminal("\n", tty=True))

    assert cli.run("upgrade", cli.upgradable()[0]) is ExitCode.NEEDS_CONFIRMATION
    assert "nothing changed" in cli.err.getvalue()


RISK = RiskySetting(
    "LocalManifestFiles", "--manifest", "install from a local manifest", "Turn it off."
)


def test_a_yes_at_the_prompt_accepts_risky_settings() -> None:
    cli = Harness(Terminal("y\n", tty=True))
    cli.probe.risks = (RISK,)

    assert cli.run("upgrade", cli.upgradable()[0]) is ExitCode.OK
    assert "Notice: LocalManifestFiles is on" in cli.out.getvalue()
    assert "--manifest" in cli.out.getvalue()
    assert cli.acknowledgements.names == {"LocalManifestFiles", INSTALLER_NOTICE}


def test_the_yes_flag_warns_but_accepts_nothing() -> None:
    cli = Harness()
    cli.probe.risks = (RISK,)

    assert cli.run("upgrade", cli.upgradable()[0], "--yes") is ExitCode.OK
    assert "LocalManifestFiles is on" in cli.out.getvalue()
    assert cli.acknowledgements.names == {INSTALLER_NOTICE}, "no risky setting is accepted"


def test_an_accepted_setting_is_not_mentioned() -> None:
    cli = Harness()
    cli.probe.risks = (RISK,)
    cli.acknowledgements.names.add("LocalManifestFiles")

    assert cli.run("upgrade", cli.upgradable()[0], "--yes") is ExitCode.OK
    assert "LocalManifestFiles" not in cli.out.getvalue()


def test_an_acceptance_that_cannot_be_saved_says_so() -> None:
    cli = Harness(Terminal("y\n", tty=True))
    cli.probe.risks = (RISK,)
    cli.acknowledgements.fail = True

    assert cli.run("upgrade", cli.upgradable()[0]) is ExitCode.OK
    assert "will ask again" in cli.err.getvalue()


def test_doctor_marks_a_warning() -> None:
    cli = Harness()
    out = io.StringIO()
    Cli(cli.service, doctor=lambda: [Check("X", ok=True, detail="d", warn=True)], out=out).run(
        Parser.build().parse_args(["doctor"])
    )

    assert out.getvalue() == "WARN  X: d\n"


def test_uninstall_needs_its_own_flag_even_with_yes() -> None:
    cli = Harness()
    target = next(iter(cli.world.installed))

    assert cli.run("uninstall", target, "--yes") is ExitCode.NEEDS_CONFIRMATION
    assert target in cli.world.installed


def test_uninstall_with_confirmation() -> None:
    cli = Harness()
    target = next(i for i in cli.world.installed if "Broken" not in i)

    assert cli.run("uninstall", target, "--yes", "--confirm-uninstall") is ExitCode.OK
    assert target not in cli.world.installed


def test_uninstall_of_several_versions_needs_to_know_which() -> None:
    cli = Harness()
    target = cli.world.add_side_by_side()
    versions = cli.world.side_by_side[target]

    assert cli.run("uninstall", target, "--yes", "--confirm-uninstall") is ExitCode.ERROR
    assert cli.world.side_by_side[target] == versions
    assert "--version" in cli.err.getvalue()
    assert ", ".join(versions) in cli.err.getvalue()


def test_uninstall_removes_only_the_versions_named() -> None:
    cli = Harness()
    target = cli.world.add_side_by_side()
    newest, middle, oldest = cli.world.side_by_side[target]

    code = cli.run("uninstall", target, "--version", oldest, "--version", middle,
                   "--yes", "--confirm-uninstall")  # fmt: skip

    assert code is ExitCode.OK
    assert cli.world.side_by_side[target] == (newest,)


def test_uninstall_refuses_a_version_that_is_not_installed() -> None:
    cli = Harness()
    several = cli.world.add_side_by_side()
    single = next(i for i in cli.world.installed if i != several)

    for target in (several, single):
        code = cli.run("uninstall", target, "--version", "77.7", "--yes", "--confirm-uninstall")
        assert code is ExitCode.ERROR
        assert target in cli.world.installed


def test_uninstall_takes_the_version_of_a_package_with_one() -> None:
    cli = Harness()
    target = next(i for i in cli.world.installed if "Broken" not in i)
    version = cli.world.installed[target].package.installed_version or ""

    code = cli.run("uninstall", target, "--version", version, "--yes", "--confirm-uninstall")

    assert code is ExitCode.OK
    assert target not in cli.world.installed


def test_uninstall_takes_versions_for_one_package_only() -> None:
    cli = Harness()
    two = list(cli.world.installed)[:2]

    code = cli.run("uninstall", *two, "--version", "1.0", "--yes", "--confirm-uninstall")

    assert code is ExitCode.ERROR
    assert "one package id" in cli.err.getvalue()


def test_failures_exit_with_three_and_json_summary() -> None:
    cli = Harness()
    broken = [i for i in cli.world.installed if "Broken" in i]
    assert broken, "the synthetic world always has a failing package"

    code = cli.run("uninstall", broken[0], "--yes", "--confirm-uninstall", "--json")

    assert code is ExitCode.ITEMS_FAILED
    assert json.loads(cli.out.getvalue())["results"][0]["status"] == "failed"


def test_restart_needed_is_reported() -> None:
    cli = Harness()
    restart = next(
        e.package.id
        for e in cli.world.installed.values()
        if "Restart" in e.package.id and "Broken" not in e.package.id
    )

    cli.run("uninstall", restart, "--yes", "--confirm-uninstall")

    assert "Restart Windows" in cli.out.getvalue()


def test_upgrade_all_skips_pinned_and_unknown() -> None:
    cli = Harness()

    cli.run("upgrade", "--all", "--dry-run", "--json")

    ids = {row["id"] for row in json.loads(cli.out.getvalue())["items"]}
    packages = {e.package.id: e.package for e in cli.world.installed.values()}
    assert ids
    assert not any(packages[i].pinned or packages[i].has_unknown_version for i in ids)


def test_ids_and_all_together_are_a_usage_error() -> None:
    cli = Harness()

    assert cli.run("upgrade", "Contoso.X", "--all") is ExitCode.ERROR


def test_unknown_ids_are_errors() -> None:
    cli = Harness()

    assert cli.run("upgrade", "Contoso.NotHere", "--yes") is ExitCode.ERROR
    assert "not installed" in cli.err.getvalue()


def test_install_by_exact_id() -> None:
    cli = Harness()
    available = next(
        e.package.id
        for e in cli.world.catalog.values()
        if e.package.id not in cli.world.installed and "Broken" not in e.package.id
    )

    assert cli.run("install", available, "--yes") is ExitCode.OK
    assert available in cli.world.installed


def test_install_unknown_id_is_an_error() -> None:
    cli = Harness()

    assert cli.run("install", "Contoso.Nope", "--yes") is ExitCode.ERROR


def test_nothing_to_do() -> None:
    cli = Harness()

    assert cli.run("upgrade") is ExitCode.OK
    assert "Nothing to do" in cli.out.getvalue()


@pytest.mark.parametrize(("action", "calls"), [("status", []), ("install", ["install"]),
                                               ("uninstall", ["uninstall"])])  # fmt: skip
def test_broker_commands(action: str, calls: list[str]) -> None:
    cli = Harness()

    assert cli.run("broker", action) is ExitCode.OK
    assert cli.admin_calls == calls
    assert "Broker: Ready" in cli.out.getvalue()


@pytest.mark.parametrize(
    ("state", "stated"),
    [
        (BrokerState.NOT_INSTALLED, True),
        (BrokerState.HASH_MISMATCH, False),
        (BrokerState.READY, False),
    ],
)
def test_only_a_first_broker_install_states_the_risk(state: BrokerState, stated: bool) -> None:
    cli = Harness()
    cli.broker_state = state

    assert cli.run("broker", "install") is ExitCode.OK
    assert cli.admin_calls == ["install"]
    assert ("can change anything" in cli.out.getvalue()) is stated


def test_broker_unavailable() -> None:
    harness = Harness()
    cli = Cli(harness.service, out=harness.out, err=harness.err)

    assert cli.run(Parser.build().parse_args(["broker", "status"])) is ExitCode.ERROR


def test_doctor() -> None:
    cli = Harness()

    assert cli.run("doctor") is ExitCode.OK
    assert "OK    module: 1.28.240" in cli.out.getvalue()


def test_doctor_failure_exits_one() -> None:
    harness = Harness()
    cli = Cli(
        harness.service,
        doctor=lambda: [Check("module", ok=False, detail="missing")],
        out=harness.out,
        err=harness.err,
    )

    assert cli.run(Parser.build().parse_args(["doctor"])) is ExitCode.ERROR


def test_usage_errors_exit_two() -> None:
    with pytest.raises(SystemExit) as raised:
        Parser.build().parse_args(["uninstall"])

    assert raised.value.code == ExitCode.USAGE


def test_table_writer_aligns_and_cleans() -> None:
    out = io.StringIO()

    TableWriter.write(out, ("A", "B"), [("x\x1b[2Jy", "long value")])

    assert out.getvalue().splitlines() == ["A   B", "--  ----------", "xy  long value"]


def test_application_demo_list(capsys: pytest.CaptureFixture[str]) -> None:
    assert Application.main(["--demo", "list", "--json"]) == ExitCode.OK

    assert json.loads(capsys.readouterr().out)


def test_application_bad_settings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "config.toml"
    bad.write_text("[routing]\nunknown = 'sometimes'\n", encoding="utf-8")

    assert Application.main(["--config", str(bad), "--demo", "list"]) == ExitCode.ERROR
    assert "Settings error" in capsys.readouterr().err


def test_application_warns_about_an_unknown_theme(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "config.toml"
    bad.write_text("[ui]\ntheme = 'neon'\n", encoding="utf-8")

    assert Application.main(["--config", str(bad), "--demo", "list"]) == ExitCode.OK
    assert "Settings warning" in capsys.readouterr().err


def test_a_theme_picked_in_the_app_is_saved(
    isolated_user_folders: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pick_light(app: WingbayApp) -> None:
        app.theme = DARK.name
        app.action_toggle_theme()

    monkeypatch.setattr(WingbayApp, "run", pick_light)

    assert Application.main(["--demo"]) == ExitCode.OK

    saved = isolated_user_folders / "config" / "wingbay" / "config.toml"
    assert SettingsLoader.load(saved).theme == "light"


def test_demo_backend_doctor(tmp_path: Path) -> None:
    backend = Backends.demo(Settings(), AppPaths(tmp_path / "config", tmp_path / "state"))

    assert backend.doctor is not None
    assert backend.doctor()[0].ok
    assert backend.demo


def test_config_path_lists_settings_and_logs(
    isolated_user_folders: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert Application.main(["--demo", "config", "path", "--json"]) == ExitCode.OK

    rows = {row["name"]: row for row in json.loads(capsys.readouterr().out)}
    settings = rows["settings file"]
    assert settings["path"] == str(isolated_user_folders / "config" / "wingbay" / "config.toml")
    assert settings["exists"] is False
    assert rows["logs folder"]["path"].endswith(str(Path("state", "wingbay", "logs")))


def test_config_path_prints_a_table(capsys: pytest.CaptureFixture[str]) -> None:
    assert Application.main(["--demo", "config", "path"]) == ExitCode.OK

    out = capsys.readouterr().out
    assert out.startswith("What")
    assert "Settings File" in out


def test_startup_moves_old_settings_and_says_so(
    isolated_user_folders: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = isolated_user_folders / "AppData" / "Roaming" / "Wingbay" / "config.toml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text('[ui]\ntheme = "light"\n', encoding="utf-8")

    assert Application.main(["--demo", "list", "--json"]) == ExitCode.OK

    assert "Moved settings from" in capsys.readouterr().err
    assert (isolated_user_folders / "config" / "wingbay" / "config.toml").exists()


def test_an_explicit_config_skips_the_move(
    isolated_user_folders: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = isolated_user_folders / "AppData" / "Roaming" / "Wingbay" / "config.toml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("", encoding="utf-8")
    chosen = tmp_path / "chosen.toml"
    chosen.write_text("", encoding="utf-8")

    assert Application.main(["--config", str(chosen), "--demo", "list", "--json"]) == ExitCode.OK

    assert "Moved settings" not in capsys.readouterr().err
    assert legacy.exists()


def test_print_winget_commands_with_dry_run() -> None:
    cli = Harness()
    target = cli.upgradable()[0]

    cli.run("upgrade", target, "--dry-run", "--print-winget-commands")

    out = cli.out.getvalue()
    assert "WinGet commands (run them yourself in a terminal):" in out
    assert f"winget upgrade --exact --id {target} --version" in out


def test_json_plan_carries_the_winget_command() -> None:
    cli = Harness()
    target = cli.upgradable()[0]

    cli.run("upgrade", target, "--dry-run", "--json", "--print-winget-commands")

    row = json.loads(cli.out.getvalue())["items"][0]
    assert row["wingetCommand"].startswith(f"winget upgrade --exact --id {target}")


def test_failures_show_reason_meaning_and_command() -> None:
    cli = Harness()
    broken = next(
        e.package.id
        for e in cli.world.installed.values()
        if "Broken" in e.package.id and e.package.is_upgradable
    )

    code = cli.run("upgrade", broken, "--yes")

    out = cli.out.getvalue()
    assert code == ExitCode.ITEMS_FAILED
    assert f"Failed: {broken}: installer exit 1603" in out
    assert "Meaning: The installer hit a fatal error" in out
    assert f"Run It Yourself: winget upgrade --exact --id {broken}" in out


def test_json_summary_carries_logs_and_meaning() -> None:
    cli = Harness()
    broken = next(
        e.package.id
        for e in cli.world.installed.values()
        if "Broken" in e.package.id and e.package.is_upgradable
    )

    cli.run("upgrade", broken, "--yes", "--json")

    body = json.loads(cli.out.getvalue())
    row = body["results"][0]
    assert row["id"] == broken
    assert row["exitCode"] == 1603
    assert row["meaning"].startswith("The installer hit a fatal error")
    assert row["wingetCommand"].startswith("winget upgrade")
    assert {"runLog", "logFolder"} <= body.keys()


@pytest.mark.parametrize(
    ("state", "ok", "hint"),
    [
        (BrokerState.READY, True, None),
        (BrokerState.NOT_INSTALLED, True, "'wingbay broker install'"),
        (BrokerState.HASH_MISMATCH, False, "'wingbay broker install'"),
        (BrokerState.UNSUPPORTED, True, None),
    ],
)
def test_doctor_broker_hint_fits_its_state(state: BrokerState, ok: bool, hint: str | None) -> None:
    check = Backends.broker_check(state)

    assert check.name == "Broker"
    assert check.ok is ok
    if hint is None:
        assert "broker install" not in check.detail
    else:
        assert hint in check.detail


def test_history_prints_newest_first() -> None:
    cli = Harness()
    first, second = cli.upgradable()[:2]
    assert cli.run("upgrade", first, "--yes") is ExitCode.OK
    assert cli.run("upgrade", second, "--yes") is ExitCode.OK
    cli.out.truncate(0)
    cli.out.seek(0)

    assert cli.run("history") is ExitCode.OK
    text = cli.out.getvalue()
    assert text.startswith("Time")
    assert text.index(second) < text.index(first)


def test_history_filters_limits_and_prints_json() -> None:
    cli = Harness()
    first, second = cli.upgradable()[:2]
    cli.run("upgrade", first, second, "--yes")
    cli.out.truncate(0)
    cli.out.seek(0)

    assert cli.run("history", "--json", "-n", "1") is ExitCode.OK
    rows = [json.loads(line) for line in cli.out.getvalue().splitlines()]
    assert len(rows) == 1
    assert rows[0]["status"] == "succeeded"
    cli.out.truncate(0)
    cli.out.seek(0)
    cli.run("history", "no-such-package-anywhere")
    assert "Nothing in the history matches." in cli.out.getvalue() + cli.err.getvalue()


def test_an_empty_history_says_so() -> None:
    cli = Harness()

    assert cli.run("history") is ExitCode.OK
    assert "No history yet." in cli.out.getvalue() + cli.err.getvalue()


# A broker that stops mid-run (ADR-0021)


def admin_seqs(harness: Harness) -> list[int]:
    proposal = harness.service.propose(
        [Request(p, Action.UPGRADE) for p in harness.service.installed() if p.is_upgradable]
    )
    return [item.seq for item in proposal.plan.admin_items]


def test_a_stopped_broker_without_a_terminal_stops_the_run() -> None:
    harness = Harness()
    harness.gateway.lose_before = {admin_seqs(harness)[0]}

    code = harness.run("upgrade", "--all", "--yes")

    err = harness.err.getvalue()
    assert "The broker stopped during the run: Broker error: idle timeout." in err
    assert "Not a terminal, so the run stops here." in err
    assert code is ExitCode.ITEMS_FAILED
    assert harness.gateway.prompts == 1, "no restart without an answer"


@pytest.mark.parametrize(
    ("answer", "recovery"),
    [("r\n", BrokerRecovery.RESTART), ("o\n", BrokerRecovery.ONE_BY_ONE),
     ("x\ns\n", BrokerRecovery.STOP), ("", BrokerRecovery.STOP)],
)  # fmt: skip
def test_a_stopped_broker_asks_at_a_terminal(answer: str, recovery: BrokerRecovery) -> None:
    harness = Harness(Terminal(answer, tty=True))
    cli = Cli(harness.service, out=harness.out, err=harness.err, stdin=harness.stdin)

    assert cli._broker_lost(BrokerProblem("idle timeout"), 3) is recovery
    assert "Administrator steps left: 3." in harness.err.getvalue()


def test_the_installer_notice_prints_once_and_yes_accepts_it() -> None:
    cli = Harness()
    cli.acknowledgements.names.clear()
    first, second = cli.upgradable()[:2]

    assert cli.run("upgrade", first, "--yes", "--json") is ExitCode.OK
    assert messages.NOTICE_LINES[0] in cli.err.getvalue(), "on stderr"
    assert messages.NOTICE_LINES[0] not in cli.out.getvalue(), "JSON output stays clean"
    assert INSTALLER_NOTICE in cli.acknowledgements.names
    cli.err.truncate(0)
    cli.err.seek(0)
    assert cli.run("upgrade", second, "--yes") is ExitCode.OK
    assert messages.NOTICE_LINES[0] not in cli.err.getvalue(), "only once"


def test_a_no_at_the_prompt_leaves_the_notice_unaccepted() -> None:
    cli = Harness(Terminal("n\n", tty=True))
    cli.acknowledgements.names.clear()

    assert cli.run("upgrade", cli.upgradable()[0]) is ExitCode.NEEDS_CONFIRMATION
    assert messages.NOTICE_LINES[3] in cli.err.getvalue()
    assert cli.acknowledgements.names == set()
