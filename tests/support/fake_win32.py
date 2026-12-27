"""An in-memory Win32 double for launcher and installation tests."""

from __future__ import annotations

import json
from collections import deque

from wingbay.elevation.win32 import (
    FOLDERID_PROGRAM_DATA,
    FOLDERID_PROGRAM_FILES,
    FOLDERID_SYSTEM,
    StartedProcess,
)
from wingbay.exceptions import BrokerError


class FakeWin32:
    """Records calls and replays scripted broker lines."""

    def __init__(self, root: str = "X:/") -> None:
        self.folders = {
            FOLDERID_PROGRAM_FILES: f"{root}Program Files",
            FOLDERID_SYSTEM: f"{root}Windows/System32",
            FOLDERID_PROGRAM_DATA: f"{root}ProgramData",
        }
        self.replies: deque[bytes] = deque()
        self.written: list[dict[str, object]] = []
        self.closed: list[int] = []
        self.pipes: list[tuple[str, str]] = []
        self.client = 4242
        self.exit_code: int | None = 0
        self.runas: list[tuple[str, str]] = []
        self.connect_error: BrokerError | None = None

    def reply(self, *messages: dict[str, object], chunked: bool = False) -> None:
        """Queue broker messages for the next reads."""
        for message in messages:
            data = (json.dumps(message) + "\n").encode()
            if chunked:
                self.replies.extend(data[i : i + 7] for i in range(0, len(data), 7))
            else:
                self.replies.append(data)

    def current_user_sid(self) -> str:
        return "S-1-5-21-1-2-3-1001"

    def create_pipe(self, name: str, sddl: str) -> int:
        self.pipes.append((name, sddl))
        return 11

    def connect_pipe(self, pipe: int, process: int | None, timeout_ms: int) -> None:  # noqa: ARG002 - protocol signature
        if self.connect_error is not None:
            raise self.connect_error

    def client_pid(self, pipe: int) -> int:  # noqa: ARG002 - protocol signature
        return self.client

    def read(self, pipe: int, process: int | None, timeout_ms: int) -> bytes:  # noqa: ARG002 - protocol signature
        return self.replies.popleft() if self.replies else b""

    def write(self, pipe: int, data: bytes, timeout_ms: int) -> None:  # noqa: ARG002 - protocol signature
        self.written.append(json.loads(data))

    def close(self, handle: int) -> None:
        self.closed.append(handle)

    def wait_process(self, process: int, timeout_ms: int) -> int | None:  # noqa: ARG002 - protocol signature
        return self.exit_code

    def known_folder(self, folder_id: str) -> str:
        return self.folders[folder_id]

    def shell_execute_runas(self, file: str, parameters: str) -> StartedProcess:
        self.runas.append((file, parameters))
        return StartedProcess(99, 4242)
