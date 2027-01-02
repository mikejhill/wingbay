"""Catalog and user-route runner adapters over the PowerShell 5.1 bridge process."""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from importlib import resources
from pathlib import Path
from typing import Final, cast

from wingbay.packages.core.errors import BridgeError
from wingbay.packages.core.models import (
    Action,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    InstallerType,
    Package,
    PackageDetails,
    ReleaseNotes,
)
from wingbay.shared import DisplayText

logger = logging.getLogger(__name__)

BRIDGE_PROTOCOL: Final = 2
MIN_MODULE_VERSION: Final = (1, 28, 0)
HELLO_TIMEOUT: Final = 60.0
LIST_TIMEOUT: Final = 180.0
SEARCH_TIMEOUT: Final = 90.0
FACTS_TIMEOUT: Final = 120.0
DETAILS_TIMEOUT: Final = 30.0
INSTALLED_TIMEOUT: Final = 60.0
# Some manifests carry a whole changelog.
NOTES_LENGTH: Final = 10_000
QUIT_TIMEOUT: Final = 5.0
STDERR_LINES: Final = 20
MAX_QUERY_LENGTH: Final = 200
CREATE_NO_WINDOW: Final = 0x08000000

type EventSink = Callable[[Mapping[str, object]], None]


class BridgeCommand:
    """Build the command line that starts the bridge."""

    @staticmethod
    def script() -> Path:
        """The packaged bridge script."""
        return Path(str(resources.files("wingbay.resources") / "bridge.ps1"))

    @staticmethod
    def powershell() -> Path:
        """Windows PowerShell 5.1, which the module's COM activation requires."""
        root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        return Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"

    @classmethod
    def build(cls, module_path: str | None = None) -> list[str]:
        """Return the argument list for the bridge process."""
        command = [
            str(cls.powershell()),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(cls.script()),
        ]
        if module_path is not None:
            command += ["-ModulePath", module_path]
        return command


class BridgeProcess:
    """A long-lived JSON-lines child process; one request at a time.

    The process starts on the first request and restarts after it exits or
    times out. Requests from several threads are serialized.
    """

    def __init__(self, command: Sequence[str]) -> None:
        self._command = list(command)
        self._process: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._lock = threading.Lock()
        self._closed = False
        self._next_id = 0
        self.hello: Mapping[str, object] = {}

    @property
    def pid(self) -> int | None:
        """The running bridge's process id, or None before it starts."""
        process = self._process
        return process.pid if process is not None and process.poll() is None else None

    def request(
        self,
        op: str,
        timeout: float,
        on_event: EventSink | None = None,
        **fields: object,
    ) -> object:
        """Send one request and return its result.

        Raises:
            BridgeError: If the bridge cannot start, exits, times out, or
                reports an error for this request.
        """
        with self._lock:
            self._ensure_started()
            return self._exchange(op, timeout, on_event, fields)

    def close(self) -> None:
        """End the bridge without waiting for a read in progress; it starts no more.

        A read can take many seconds, above all the first one after Windows
        starts, and only reads run here, so ending one half way is safe.
        """
        self._closed = True
        if not self._lock.acquire(blocking=False):
            process = self._process
            if process is not None:
                process.kill()
            return
        try:
            process = self._process
            if process is None:
                return
            try:
                if process.poll() is None:
                    self._exchange("quit", QUIT_TIMEOUT, None, {})
            except BridgeError as err:
                logger.debug("Bridge quit failed: %s", err)
            self._stop()
        finally:
            self._lock.release()

    # Internals

    def _ensure_started(self) -> None:
        """Start the process and check its hello when it is not running."""
        if self._closed:
            msg = "The catalog bridge is closed"
            raise BridgeError(msg)
        if self._process is not None and self._process.poll() is None:
            return
        self._stop()
        flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            self._process = subprocess.Popen(  # noqa: S603 - fixed executable and packaged script
                self._command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
        except OSError as err:
            msg = f"Cannot start the catalog bridge: {err}"
            raise BridgeError(msg) from err
        self._lines = queue.Queue()
        self._stderr.clear()
        process = self._process
        if self._closed:  # closed while the process was starting
            process.kill()
        threading.Thread(target=self._pump_stdout, args=(process,), daemon=True).start()
        threading.Thread(target=self._pump_stderr, args=(process,), daemon=True).start()
        try:
            self.hello = BridgeContract.check(self._exchange("hello", HELLO_TIMEOUT, None, {}))
        except BridgeError:
            self._stop()
            raise

    def _exchange(
        self,
        op: str,
        timeout: float,
        on_event: EventSink | None,
        fields: Mapping[str, object],
    ) -> object:
        """Write a request and read lines until its response arrives."""
        process = self._process
        if process is None or process.stdin is None:
            msg = "The catalog bridge is not running"
            raise BridgeError(msg)
        self._next_id += 1
        request_id = self._next_id
        line = json.dumps({"id": request_id, "op": op, **fields}, ensure_ascii=False)
        try:
            process.stdin.write(line + "\n")
            process.stdin.flush()
        except OSError as err:
            self._stop()
            msg = f"The catalog bridge stopped: {err}"
            raise BridgeError(msg) from err
        deadline = time.monotonic() + timeout
        while True:
            message = self._next_message(op, deadline)
            if message.get("id") != request_id:
                logger.debug("Dropping a stale bridge line: %s", message)
                continue
            if "event" in message:
                if on_event is not None:
                    on_event(message)
                continue
            if message.get("ok") is True:
                return message.get("result")
            error = DisplayText.clean(str(message.get("error") or "unknown error"))
            msg = f"Bridge {op} failed: {error}"
            raise BridgeError(msg)

    def _next_message(self, op: str, deadline: float) -> dict[str, object]:
        """Return the next JSON object from stdout before ``deadline``."""
        try:
            line = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            self._stop()
            msg = f"The catalog bridge did not answer '{op}' in time and was stopped"
            raise BridgeError(msg) from None
        if line is None:
            detail = " / ".join(self._stderr) or "no output"
            self._stop()
            msg = f"The catalog bridge exited: {DisplayText.clean(detail, limit=500)}"
            raise BridgeError(msg)
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            logger.debug("Ignoring a non-JSON bridge line: %s", line[:200])
            return {}
        return cast("dict[str, object]", message) if isinstance(message, dict) else {}

    def _pump_stdout(self, process: subprocess.Popen[str]) -> None:
        """Move stdout lines to the queue; None marks the end."""
        assert process.stdout is not None  # noqa: S101 - set by Popen(stdout=PIPE)
        for line in process.stdout:
            self._lines.put(line.rstrip("\r\n"))
        self._lines.put(None)

    def _pump_stderr(self, process: subprocess.Popen[str]) -> None:
        """Keep the last stderr lines for error messages."""
        assert process.stderr is not None  # noqa: S101 - set by Popen(stderr=PIPE)
        for line in process.stderr:
            text = line.strip()
            if text:
                self._stderr.append(text)
                logger.debug("bridge: %s", text)

    def _stop(self) -> None:
        """Kill the process if it is still running and forget it."""
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=QUIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            logger.warning("Bridge process %d did not exit", process.pid)


class BridgeContract:
    """Check the bridge hello: protocol, module version, and start errors."""

    @staticmethod
    def check(result: object) -> Mapping[str, object]:
        """Return the hello fields, or raise if the bridge cannot serve.

        Raises:
            BridgeError: On a protocol or module mismatch, or a start error.
        """
        if not isinstance(result, dict):
            msg = "The catalog bridge sent a malformed hello"
            raise BridgeError(msg)
        if result.get("protocol") != BRIDGE_PROTOCOL:
            got = result.get("protocol")
            msg = f"Catalog bridge protocol {got}; expected {BRIDGE_PROTOCOL}"
            raise BridgeError(msg)
        error = result.get("error")
        if error:
            raise BridgeError(DisplayText.clean(str(error)))
        version = BridgeContract.version(result.get("module"))
        if version < MIN_MODULE_VERSION:
            wanted = ".".join(map(str, MIN_MODULE_VERSION))
            msg = (
                f"Microsoft.WinGet.Client {result.get('module')} is too old; "
                f"run 'Update-Module Microsoft.WinGet.Client' (need {wanted} or later)"
            )
            raise BridgeError(msg)
        return cast("dict[str, object]", result)

    @staticmethod
    def version(value: object) -> tuple[int, ...]:
        """Parse a dotted version; anything unparsable is (0,)."""
        try:
            return tuple(int(part) for part in str(value).split("."))
        except ValueError:
            return (0,)


class BridgeRows:
    """Convert bridge rows into domain objects."""

    @staticmethod
    def text(row: Mapping[str, object], key: str, *, limit: int = 300) -> str | None:
        """Return a non-empty cleaned string field, or None."""
        value = row.get(key)
        if value is None:
            return None
        text = DisplayText.clean(str(value), limit=limit).strip()
        return text or None

    @classmethod
    def package(cls, row: object) -> Package | None:
        """Return a package, or None for a row without an id."""
        if not isinstance(row, dict):
            return None
        package_id = cls.text(row, "id")
        if package_id is None:
            return None
        return Package(
            id=package_id,
            name=cls.text(row, "name") or package_id,
            installed_version=cls.text(row, "installed"),
            available_version=cls.text(row, "available"),
            source=cls.text(row, "source"),
            newer_version=cls.text(row, "newer"),
        )

    @classmethod
    def facts(cls, row: Mapping[str, object]) -> InstallerFacts:
        """Return installer facts from a facts row."""
        return InstallerFacts(
            elevation=ElevationRequirement.parse(cls.text(row, "elevation")),
            scope=InstallerScope.parse(cls.text(row, "scope")),
            installer_type=InstallerType.parse(cls.text(row, "installerType")),
            nested_type=InstallerType.parse(cls.text(row, "nestedType")),
            installed_scope=InstallerScope.parse(cls.text(row, "installedScope")),
            installed_type=InstallerType.parse(cls.text(row, "installedType")),
            source=cls.text(row, "source"),
            has_installer=row.get("applicable") is not False,
        )

    @staticmethod
    def rows(result: object) -> list[object]:
        """Return the list a list-shaped request produced."""
        if result is None:
            return []
        if not isinstance(result, list):
            msg = "The catalog bridge sent a malformed list"
            raise BridgeError(msg)
        return cast("list[object]", result)


class PowerShellCatalog:
    """PackageCatalog adapter backed by the bridge."""

    def __init__(self, bridge: BridgeProcess) -> None:
        self._bridge = bridge

    def installed(self) -> list[Package]:
        """Return every installed package."""
        rows = BridgeRows.rows(self._bridge.request("list", LIST_TIMEOUT))
        return [package for row in rows if (package := BridgeRows.package(row))]

    def search(self, query: str) -> list[Package]:
        """Return catalog packages matching ``query``."""
        text = query.strip()
        if not text:
            return []
        return self._search(text, remote=False)

    def search_remote(self, query: str) -> list[Package]:
        """Return packages matching ``query`` from network sources such as msstore."""
        text = query.strip()
        if not text:
            return []
        return self._search(text, remote=True)

    def _search(self, text: str, *, remote: bool) -> list[Package]:
        rows = BridgeRows.rows(
            self._bridge.request(
                "search", SEARCH_TIMEOUT, query=text[:MAX_QUERY_LENGTH], remote=remote
            )
        )
        return [package for row in rows if (package := BridgeRows.package(row))]

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:
        """Return the version an install would get, keyed by package id."""
        if not packages:
            return {}
        ids = [package.id for package in packages]
        rows = BridgeRows.rows(self._bridge.request("versions", FACTS_TIMEOUT, ids=ids))
        found: dict[str, str] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            fields = cast("dict[str, object]", row)
            package_id, version = BridgeRows.text(fields, "id"), BridgeRows.text(fields, "version")
            if package_id is not None and version is not None:
                found[package_id] = version
        return found

    def installed_versions(self, package_id: str) -> tuple[str, ...]:
        """Return the versions of one package installed right now."""
        rows = BridgeRows.rows(
            self._bridge.request("installed", INSTALLED_TIMEOUT, packageId=package_id)
        )
        fields = [cast("dict[str, object]", row) for row in rows if isinstance(row, dict)]
        return tuple(BridgeRows.text(row, "version") or "Unknown" for row in fields)

    def details(self, package: Package) -> PackageDetails:
        """Return what ``package`` is, from its catalog manifest."""
        result = self._bridge.request("details", DETAILS_TIMEOUT, packageId=package.id)
        if not isinstance(result, dict):
            msg = "The catalog bridge sent malformed package details"
            raise BridgeError(msg)
        fields = cast("dict[str, object]", result)
        return PackageDetails(
            description=BridgeRows.text(fields, "description"),
            publisher=BridgeRows.text(fields, "publisher"),
            homepage=BridgeRows.text(fields, "homepage"),
            license=BridgeRows.text(fields, "license"),
            license_url=BridgeRows.text(fields, "licenseUrl"),
        )

    def releases(self, package: Package) -> tuple[str, ...]:
        """Return every version of ``package`` the sources offer, in any order."""
        rows = BridgeRows.rows(
            self._bridge.request("releases", DETAILS_TIMEOUT, packageId=package.id)
        )
        fields = [cast("dict[str, object]", row) for row in rows if isinstance(row, dict)]
        return tuple(v for row in fields if (v := BridgeRows.text(row, "version")) is not None)

    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:
        """Return what ``version`` changed, from its manifest."""
        result = self._bridge.request(
            "releaseNotes", DETAILS_TIMEOUT, packageId=package.id, version=version or ""
        )
        if not isinstance(result, dict):
            msg = "The catalog bridge sent malformed release notes"
            raise BridgeError(msg)
        fields = cast("dict[str, object]", result)
        return ReleaseNotes(
            version=BridgeRows.text(fields, "version"),
            text=BridgeRows.text(fields, "notes", limit=NOTES_LENGTH),
            url=BridgeRows.text(fields, "url"),
        )

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
        """Return elevation facts keyed by package id."""
        if not packages:
            return {}
        ids = [package.id for package in packages]
        rows = BridgeRows.rows(
            self._bridge.request("facts", FACTS_TIMEOUT, action=str(action), ids=ids)
        )
        facts: dict[str, InstallerFacts] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            fields = cast("dict[str, object]", row)
            package_id = BridgeRows.text(fields, "id")
            if package_id is not None:
                facts[package_id] = BridgeRows.facts(fields)
        return facts
