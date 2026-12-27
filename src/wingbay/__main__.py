"""Composition root: settings, adapters, and the CLI or TUI entry point."""

from __future__ import annotations

import logging
import platform
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final, override

from wingbay import VERSION
from wingbay.backend.install import Install, InstallKind
from wingbay.backend.manifest import WingetShow
from wingbay.backend.msi import WindowsInstallerGate
from wingbay.backend.processes import PortableProcesses
from wingbay.backend.self_upgrade import SelfUpgrade
from wingbay.cli import BrokerAdmin, Check, Cli, ExitCode, Location, Parser
from wingbay.config import AcknowledgementFile, Settings, SettingsLoader, SettingsWriter
from wingbay.core.ports import BrokerState
from wingbay.core.router import ElevationRouter
from wingbay.core.service import PackageService
from wingbay.exceptions import ConfigurationError
from wingbay.paths import AppPaths
from wingbay.shared import AppError

logger = logging.getLogger(__name__)


ACCEPTED: Final = "accepted"
NOT_ACCEPTED: Final = "Wingbay asks before the next run"


@dataclass(slots=True)
class Backend:
    """The wired service plus the extras the CLI needs."""

    service: PackageService
    broker_admin: BrokerAdmin | None = None
    doctor: Callable[[], list[Check]] | None = None
    closers: list[Callable[[], None]] = field(default_factory=list)
    demo: bool = False
    locations: list[Location] = field(default_factory=list)

    def close(self) -> None:
        """Release child processes."""
        for close in self.closers:
            close()


class Backends:
    """Build the demo or the real backend."""

    @staticmethod
    def demo(settings: Settings, paths: AppPaths) -> Backend:
        """Synthetic packages; nothing on this machine changes except demo logs."""
        from wingbay.backend.fake import (  # noqa: PLC0415 - keep startup lean
            FakeBrokerGateway,
            FakeCatalog,
            FakePins,
            FakeRunner,
            FakeSettingsProbe,
            FakeWorld,
            MemoryAcknowledgements,
            MemoryHistory,
        )
        from wingbay.backend.journal import FileJournal  # noqa: PLC0415 - keep startup lean

        world = FakeWorld.generate()
        gateway = FakeBrokerGateway(world)
        service = PackageService(
            FakeCatalog(world, delay=0.3),
            FakeRunner(world, delay=0.8),
            gateway,
            ElevationRouter(settings.unknown_route),
            journal=lambda: FileJournal(paths.logs_dir / "demo"),
            pin_store=FakePins(world),
            settings_probe=FakeSettingsProbe(),
            acknowledgements=MemoryAcknowledgements(),
            history_store=MemoryHistory(),
        )

        def doctor() -> list[Check]:
            return [Check("Mode", ok=True, detail="Demo - synthetic packages only.")]

        return Backend(service, None, doctor, demo=True)

    @staticmethod
    def real(settings: Settings, paths: AppPaths) -> Backend:
        """WinGet through the bridge, plus the broker when installed."""
        if sys.platform != "win32":
            msg = "Wingbay manages WinGet and needs Windows; try --demo to look around"
            raise AppError(msg)
        from wingbay.backend.bridge import (  # noqa: PLC0415 - keep startup lean
            HELLO_TIMEOUT,
            BridgeCommand,
            BridgeProcess,
            PowerShellCatalog,
        )
        from wingbay.backend.history import HistoryFile  # noqa: PLC0415 - keep startup lean
        from wingbay.backend.journal import FileJournal  # noqa: PLC0415 - keep startup lean
        from wingbay.backend.pins import WingetPins  # noqa: PLC0415 - keep startup lean
        from wingbay.backend.winget import WingetRunner  # noqa: PLC0415 - keep startup lean
        from wingbay.backend.winget_settings import WingetSettingsProbe  # noqa: PLC0415 - keep startup lean
        from wingbay.elevation.installation import BrokerInstallation  # noqa: PLC0415 - keep startup lean
        from wingbay.elevation.launcher import BrokerLauncher, ElevatedStarter  # noqa: PLC0415 - keep startup lean
        from wingbay.elevation.protocol import PlanRules  # noqa: PLC0415 - keep startup lean
        from wingbay.elevation.win32 import Win32  # noqa: PLC0415 - keep startup lean

        bridge = BridgeProcess(BridgeCommand.build(settings.module_path))
        win32 = Win32()
        installation = BrokerInstallation(win32)
        launcher = BrokerLauncher(
            win32,
            installation,
            ElevatedStarter(win32, installation),
            PlanRules(settings.broker_sources),
        )
        service = PackageService(
            PowerShellCatalog(bridge),
            WingetRunner(),
            launcher,
            ElevationRouter(settings.unknown_route),
            journal=lambda: FileJournal(paths.logs_dir, keep=settings.logs_keep),
            pin_store=WingetPins(),
            settings_probe=WingetSettingsProbe(),
            acknowledgements=AcknowledgementFile(paths.acknowledged_file),
            history_store=HistoryFile(paths.history_file, settings.history_keep),
            installer_gate=WindowsInstallerGate(),
            dependency_reader=WingetShow(),
            processes=PortableProcesses(),
        )
        admin = BrokerAdmin(installation.state, installation.install, installation.uninstall)

        def doctor() -> list[Check]:
            checks = [
                Check("Windows", ok=True, detail=platform.platform()),
                Check(
                    "PowerShell 5.1",
                    ok=BridgeCommand.powershell().exists(),
                    detail=str(BridgeCommand.powershell()),
                ),
            ]
            try:
                hello = bridge.request("hello", HELLO_TIMEOUT)
                module = hello.get("module") if isinstance(hello, dict) else None
                checks.append(Check("Microsoft.WinGet.Client", ok=True, detail=str(module)))
            except AppError as err:
                checks.append(Check("Microsoft.WinGet.Client", ok=False, detail=str(err)))
            checks.append(Backends.broker_check(installation.state()))
            checks.append(Backends.settings_check(service))
            checks.append(Backends.commands_check(Install()))
            return checks

        broker_files = [
            Location("broker folder (optional)", installation.home),
            Location("broker audit log", installation.audit_log),
        ]
        return Backend(service, admin, doctor, [bridge.close], locations=broker_files)

    @staticmethod
    def broker_check(state: BrokerState) -> Check:
        """The doctor line for the broker, with a hint that fits its state."""
        details = {
            BrokerState.READY: "Ready (one UAC prompt per run)",
            BrokerState.NOT_INSTALLED: (
                "Not Installed (optional; admin items prompt one by one; "
                "run 'wingbay broker install' to install)"
            ),
            BrokerState.HASH_MISMATCH: (
                "Outdated (the installed copy does not match this version; "
                "run 'wingbay broker install' to replace it)"
            ),
            BrokerState.UNSUPPORTED: "Unavailable (the broker needs Windows)",
        }
        ok = state in {BrokerState.READY, BrokerState.NOT_INSTALLED, BrokerState.UNSUPPORTED}
        return Check("Broker", ok=ok, detail=details[state])

    @staticmethod
    def commands_check(install: Install) -> Check:
        """The doctor line for Wingbay's own commands: a warning, never a failure (ADR-0020)."""
        problems = install.problems()
        if problems:
            return Check("Wingbay Commands", ok=True, detail=" ".join(problems), warn=True)
        if install.kind is not InstallKind.UV:
            return Check(
                "Wingbay Commands", ok=True, detail=f"Not Checked (a {install.kind.value} install)"
            )
        return Check("Wingbay Commands", ok=True, detail="Intact")

    @staticmethod
    def settings_check(service: PackageService) -> Check:
        """The doctor line for risky WinGet settings: a warning, never a failure (ADR-0018)."""
        risks = service.risky_settings()
        if not risks:
            return Check("WinGet Settings", ok=True, detail="No setting weakens WinGet's checks")
        accepted = service.acknowledged()
        parts = [
            f"{risk.name} is on ({ACCEPTED if risk.name in accepted else NOT_ACCEPTED})"
            for risk in risks
        ]
        return Check("WinGet Settings", ok=True, detail="; ".join(parts), warn=True)


class AppLog(RotatingFileHandler):
    """The app's own log while the TUI runs: a line on stderr would draw over the screen."""

    NAME: Final = "wingbay.log"
    MAX_BYTES: Final = 1_000_000

    @classmethod
    def start(cls, path: Path, level: str) -> None:
        """Send every log record to ``path`` instead of stderr; the file appears on first use."""
        handler = cls(path, maxBytes=cls.MAX_BYTES, backupCount=1, encoding="utf-8", delay=True)
        logging.basicConfig(
            level=level.upper(),
            handlers=[handler],
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            force=True,
        )

    @override
    def _open(self) -> TextIOWrapper:
        Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
        return super()._open()

    @override
    def handleError(self, record: logging.LogRecord) -> None:
        """Drop a record that cannot be written; reporting it would draw over the screen."""


class Application:
    """Parse arguments, wire adapters, and run the CLI or the TUI."""

    @classmethod
    def main(cls, argv: Sequence[str] | None = None) -> int:
        """Console-script entry point for ``wingbay`` and ``wgb``."""
        args = Parser.build().parse_args(argv)
        logging.basicConfig(
            level=args.log_level.upper(),
            stream=sys.stderr,
            format="%(levelname)s %(name)s: %(message)s",
        )
        paths = AppPaths.resolve()
        if args.config is None and (moved := paths.migrate_legacy()) is not None:
            sys.stderr.write(f"{moved}\n")
        try:
            settings = SettingsLoader.load(Path(args.config) if args.config else None)
            build = Backends.demo if args.demo else Backends.real
            backend = build(settings, paths)
        except ConfigurationError as err:
            sys.stderr.write(f"Settings error: {err}\n")
            return ExitCode.ERROR
        except AppError as err:
            sys.stderr.write(f"Error: {err}\n")
            return ExitCode.ERROR
        try:
            if args.command is None:
                AppLog.start(paths.logs_dir / AppLog.NAME, args.log_level)
                return cls._tui(backend, settings, paths)
            for warning in settings.warnings:
                sys.stderr.write(f"Settings warning: {warning}\n")
            cli = Cli(
                backend.service,
                broker_admin=backend.broker_admin,
                doctor=backend.doctor,
                locations=lambda: cls._locations(paths, settings, backend),
                self_upgrade=SelfUpgrade(Install(), VERSION).run,
            )
            return cli.run(args)
        except KeyboardInterrupt:
            sys.stderr.write("Interrupted.\n")
            return ExitCode.INTERRUPTED
        finally:
            backend.close()

    @staticmethod
    def _locations(paths: AppPaths, settings: Settings, backend: Backend) -> list[Location]:
        """Every file and folder Wingbay uses, for ``wingbay config path``."""
        locations = [
            Location("settings file", settings.path or paths.config_file),
            Location("logs folder", paths.logs_dir),
            Location("accepted WinGet settings", paths.acknowledged_file),
            Location("history", paths.history_file),
        ]
        if paths.legacy_config is not None and paths.legacy_config.exists():
            locations.append(
                Location("old settings file (move it to the settings file)", paths.legacy_config)
            )
        return locations + backend.locations

    @staticmethod
    def _notices(settings: Settings, backend: Backend) -> list[str]:
        """Startup popups: settings warnings, then broken Wingbay commands (ADR-0020)."""
        install = Install()
        if not backend.demo:
            install.sweep()
        groups = [settings.warnings, [] if backend.demo else install.problems()]
        return ["\n".join(group) for group in groups if group]

    @staticmethod
    def _tui(backend: Backend, settings: Settings, paths: AppPaths) -> int:
        """Run the interactive view; preferences set there go to the settings file."""
        from wingbay.tui.app import WingbayApp  # noqa: PLC0415 - Textual loads only for the TUI
        from wingbay.tui.preferences import Preferences  # noqa: PLC0415 - keep startup lean

        config_file = settings.path or paths.config_file
        files = tuple(
            (location.name, location.path)
            for location in Application._locations(paths, settings, backend)
        )
        app = WingbayApp(
            backend.service,
            theme_name=settings.theme,
            demo=backend.demo,
            default_type=settings.default_type,
            save_setting=lambda table, key, value: SettingsWriter.save(
                table, key, value, config_file
            ),
            release=backend.close,
            notices=Application._notices(settings, backend),
            preferences=Preferences.of(settings, files),
            broker=backend.broker_admin,
        )
        app.run()
        return app.return_code or ExitCode.OK


if __name__ == "__main__":
    sys.exit(Application.main())
