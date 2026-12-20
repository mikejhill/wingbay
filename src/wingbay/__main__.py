"""Composition root: settings, adapters, and the CLI or TUI entry point."""

from __future__ import annotations

import logging
import platform
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from wingbay.cli import BrokerAdmin, Check, Cli, ExitCode, Location, Parser
from wingbay.config import Settings, SettingsLoader, ThemeWriter
from wingbay.core.ports import BrokerState
from wingbay.core.router import ElevationRouter
from wingbay.core.service import PackageService
from wingbay.exceptions import AppError, ConfigurationError
from wingbay.paths import AppPaths

logger = logging.getLogger(__name__)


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
    def demo(settings: Settings, logs_dir: Path) -> Backend:
        """Synthetic packages; nothing on this machine changes except demo logs."""
        from wingbay.backend.fake import (  # noqa: PLC0415 - keep startup lean
            FakeBrokerGateway,
            FakeCatalog,
            FakePins,
            FakeRunner,
            FakeWorld,
        )
        from wingbay.backend.journal import FileJournal  # noqa: PLC0415

        world = FakeWorld.generate()
        gateway = FakeBrokerGateway(world)
        service = PackageService(
            FakeCatalog(world, delay=0.3),
            FakeRunner(world, delay=0.8),
            gateway,
            ElevationRouter(settings.unknown_route),
            journal=lambda: FileJournal(logs_dir / "demo"),
            pin_store=FakePins(world),
        )

        def doctor() -> list[Check]:
            return [Check("Mode", ok=True, detail="Demo - synthetic packages only.")]

        return Backend(service, None, doctor, demo=True)

    @staticmethod
    def real(settings: Settings, logs_dir: Path) -> Backend:
        """WinGet through the bridge, plus the broker when installed."""
        if sys.platform != "win32":
            msg = "WinGBay manages WinGet and needs Windows; try --demo to look around"
            raise AppError(msg)
        from wingbay.backend.bridge import (  # noqa: PLC0415 - keep startup lean
            HELLO_TIMEOUT,
            BridgeCommand,
            BridgeProcess,
            PowerShellCatalog,
        )
        from wingbay.backend.journal import FileJournal  # noqa: PLC0415
        from wingbay.backend.pins import WingetPins  # noqa: PLC0415
        from wingbay.backend.winget import WingetRunner  # noqa: PLC0415
        from wingbay.elevation.installation import BrokerInstallation  # noqa: PLC0415
        from wingbay.elevation.launcher import BrokerLauncher, ElevatedStarter  # noqa: PLC0415
        from wingbay.elevation.protocol import PlanRules  # noqa: PLC0415
        from wingbay.elevation.win32 import Win32  # noqa: PLC0415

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
            journal=lambda: FileJournal(logs_dir),
            pin_store=WingetPins(),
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
            backend = build(settings, paths.logs_dir)
        except ConfigurationError as err:
            sys.stderr.write(f"Settings error: {err}\n")
            return ExitCode.ERROR
        except AppError as err:
            sys.stderr.write(f"Error: {err}\n")
            return ExitCode.ERROR
        try:
            if args.command is None:
                return cls._tui(backend, settings, settings.path or paths.config_file)
            for warning in settings.warnings:
                sys.stderr.write(f"Settings warning: {warning}\n")
            cli = Cli(
                backend.service,
                broker_admin=backend.broker_admin,
                doctor=backend.doctor,
                locations=lambda: cls._locations(paths, settings, backend),
            )
            return cli.run(args)
        except KeyboardInterrupt:
            sys.stderr.write("Interrupted.\n")
            return ExitCode.INTERRUPTED
        finally:
            backend.close()

    @staticmethod
    def _locations(paths: AppPaths, settings: Settings, backend: Backend) -> list[Location]:
        """Every file and folder WinGBay uses, for ``wingbay config path``."""
        locations = [
            Location("settings file", settings.path or paths.config_file),
            Location("logs folder", paths.logs_dir),
        ]
        if paths.legacy_config is not None and paths.legacy_config.exists():
            locations.append(
                Location("old settings file (move it to the settings file)", paths.legacy_config)
            )
        return locations + backend.locations

    @staticmethod
    def _tui(backend: Backend, settings: Settings, config_file: Path) -> int:
        """Run the interactive view; a theme picked there is saved in ``config_file``."""
        from wingbay.tui.app import WingbayApp  # noqa: PLC0415 - Textual loads only for the TUI

        app = WingbayApp(
            backend.service,
            theme_name=settings.theme,
            demo=backend.demo,
            save_theme=lambda theme: ThemeWriter.save(theme, config_file),
            notices=settings.warnings,
        )
        app.run()
        return app.return_code or ExitCode.OK


if __name__ == "__main__":
    sys.exit(Application.main())
