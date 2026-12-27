"""Win32 calls for the broker: pipes, ShellExecuteEx, tokens, and known folders."""

from __future__ import annotations

import ctypes.wintypes
import sys
from dataclasses import dataclass
from typing import Final

from wingbay.exceptions import BrokerError

PIPE_ACCESS_DUPLEX: Final = 0x00000003
FILE_FLAG_FIRST_PIPE_INSTANCE: Final = 0x00080000
FILE_FLAG_OVERLAPPED: Final = 0x40000000
PIPE_TYPE_BYTE: Final = 0x00000000
PIPE_READMODE_BYTE: Final = 0x00000000
PIPE_WAIT: Final = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS: Final = 0x00000008
ERROR_IO_PENDING: Final = 997
ERROR_PIPE_CONNECTED: Final = 535
ERROR_CANCELLED: Final = 1223
ERROR_BROKEN_PIPE: Final = 109
ERROR_MORE_DATA: Final = 234
WAIT_OBJECT_0: Final = 0
WAIT_TIMEOUT: Final = 0x102
SEE_MASK_NOCLOSEPROCESS: Final = 0x00000040
SEE_MASK_NOASYNC: Final = 0x00000100
SEE_MASK_FLAG_NO_UI: Final = 0x00000400
SW_HIDE: Final = 0
TOKEN_QUERY: Final = 0x0008
TOKEN_USER_CLASS: Final = 1
SDDL_REVISION_1: Final = 1
INVALID_HANDLE_VALUE: Final = ctypes.c_void_p(-1).value
GENERIC_READ: Final = 0x80000000
GENERIC_WRITE: Final = 0x40000000
OPEN_EXISTING: Final = 3
SECURITY_IDENTIFICATION: Final = 0x00010000
SECURITY_SQOS_PRESENT: Final = 0x00100000
PIPE_BUFFER_BYTES: Final = 65_536
FOLDERID_PROGRAM_FILES: Final = "{905E63B6-C1BF-494E-B29C-65B732D3D21A}"
FOLDERID_SYSTEM: Final = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
FOLDERID_PROGRAM_DATA: Final = "{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}"


class SECURITY_ATTRIBUTES(ctypes.Structure):
    """Win32 SECURITY_ATTRIBUTES."""

    _fields_ = (
        ("nLength", ctypes.wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.wintypes.LPVOID),
        ("bInheritHandle", ctypes.wintypes.BOOL),
    )


class OVERLAPPED(ctypes.Structure):
    """Win32 OVERLAPPED (offset union flattened)."""

    _fields_ = (
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", ctypes.wintypes.DWORD),
        ("OffsetHigh", ctypes.wintypes.DWORD),
        ("hEvent", ctypes.wintypes.HANDLE),
    )


class SHELLEXECUTEINFOW(ctypes.Structure):
    """Win32 SHELLEXECUTEINFOW."""

    _fields_ = (
        ("cbSize", ctypes.wintypes.DWORD),
        ("fMask", ctypes.wintypes.ULONG),
        ("hwnd", ctypes.wintypes.HWND),
        ("lpVerb", ctypes.wintypes.LPCWSTR),
        ("lpFile", ctypes.wintypes.LPCWSTR),
        ("lpParameters", ctypes.wintypes.LPCWSTR),
        ("lpDirectory", ctypes.wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.wintypes.HINSTANCE),
        ("lpIDList", ctypes.wintypes.LPVOID),
        ("lpClass", ctypes.wintypes.LPCWSTR),
        ("hkeyClass", ctypes.wintypes.HKEY),
        ("dwHotKey", ctypes.wintypes.DWORD),
        ("hIconOrMonitor", ctypes.wintypes.HANDLE),
        ("hProcess", ctypes.wintypes.HANDLE),
    )


class GUID(ctypes.Structure):
    """Win32 GUID."""

    _fields_ = (
        ("Data1", ctypes.wintypes.DWORD),
        ("Data2", ctypes.wintypes.WORD),
        ("Data3", ctypes.wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    )


@dataclass(frozen=True, slots=True)
class StartedProcess:
    """A process handle and id returned by a launch."""

    handle: int
    pid: int


class Win32:
    """Thin, typed wrappers over the Win32 functions the launcher uses."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            msg = "The broker needs Windows"
            raise BrokerError(msg)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self._ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        self._declare()

    # Pipes

    def create_pipe(self, name: str, sddl: str) -> int:
        """Create the only instance of an overlapped duplex pipe guarded by ``sddl``.

        Raises:
            BrokerError: If the name already exists (squatting) or creation fails.
        """
        descriptor = ctypes.wintypes.LPVOID()
        if not self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, SDDL_REVISION_1, ctypes.byref(descriptor), None
        ):
            self._fail("convert the pipe security descriptor")
        try:
            attributes = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
            handle = self._kernel32.CreateNamedPipeW(
                rf"\\.\pipe\{name}",
                PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE | FILE_FLAG_OVERLAPPED,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                1,
                PIPE_BUFFER_BYTES,
                PIPE_BUFFER_BYTES,
                0,
                ctypes.byref(attributes),
            )
        finally:
            self._kernel32.LocalFree(descriptor)
        if handle == INVALID_HANDLE_VALUE or handle is None:
            self._fail(f"create pipe {name}")
        return int(handle)

    def open_pipe_client(self, name: str) -> int:
        """Open a pipe as a client with identification-only impersonation (tests)."""
        handle = self._kernel32.CreateFileW(
            rf"\\.\pipe\{name}",
            GENERIC_READ | GENERIC_WRITE,
            0,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION,
            None,
        )
        if handle == INVALID_HANDLE_VALUE or handle is None:
            self._fail(f"open pipe {name}")
        return int(handle)

    def connect_pipe(self, pipe: int, process: int | None, timeout_ms: int) -> None:
        """Wait for a client, the launched process to exit, or the timeout.

        Raises:
            BrokerError: On timeout, if the process exits first, or on failure.
        """
        overlapped, event = self._overlapped()
        try:
            if not self._kernel32.ConnectNamedPipe(pipe, ctypes.byref(overlapped)):
                error = ctypes.get_last_error()
                if error == ERROR_PIPE_CONNECTED:
                    return
                if error != ERROR_IO_PENDING:
                    self._fail("wait for the broker to connect", error)
                self._wait_io(pipe, overlapped, event, process, timeout_ms, "connect")
        finally:
            self._kernel32.CloseHandle(event)

    def read(self, pipe: int, process: int | None, timeout_ms: int) -> bytes:
        """Read up to one buffer from the pipe; empty bytes mean the pipe closed."""
        overlapped, event = self._overlapped()
        buffer = ctypes.create_string_buffer(PIPE_BUFFER_BYTES)
        try:
            ok = self._kernel32.ReadFile(
                pipe, buffer, PIPE_BUFFER_BYTES, None, ctypes.byref(overlapped)
            )
            error = 0 if ok else ctypes.get_last_error()
            if error == ERROR_BROKEN_PIPE:
                return b""
            if error not in {0, ERROR_IO_PENDING, ERROR_MORE_DATA}:
                self._fail("read from the broker", error)
            count = self._wait_io(pipe, overlapped, event, process, timeout_ms, "read")
            return buffer.raw[:count]
        finally:
            self._kernel32.CloseHandle(event)

    def write(self, pipe: int, data: bytes, timeout_ms: int) -> None:
        """Write all of ``data`` to the pipe."""
        overlapped, event = self._overlapped()
        try:
            ok = self._kernel32.WriteFile(pipe, data, len(data), None, ctypes.byref(overlapped))
            error = 0 if ok else ctypes.get_last_error()
            if error not in {0, ERROR_IO_PENDING}:
                self._fail("write to the broker", error)
            written = self._wait_io(pipe, overlapped, event, None, timeout_ms, "write")
            if written != len(data):
                msg = "Short write to the broker pipe"
                raise BrokerError(msg)
        finally:
            self._kernel32.CloseHandle(event)

    def client_pid(self, pipe: int) -> int:
        """Return the process id of the connected client."""
        value = ctypes.wintypes.ULONG()
        if not self._kernel32.GetNamedPipeClientProcessId(pipe, ctypes.byref(value)):
            self._fail("read the broker's process id")
        return int(value.value)

    # Processes

    def shell_execute_runas(self, file: str, parameters: str) -> StartedProcess:
        """Start ``file`` elevated with a hidden window: this is the UAC prompt.

        Raises:
            BrokerError: If the user declines the prompt or the launch fails.
        """
        info = SHELLEXECUTEINFOW()
        info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
        info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI
        info.lpVerb = "runas"
        info.lpFile = file
        info.lpParameters = parameters
        info.nShow = SW_HIDE
        if not self._shell32.ShellExecuteExW(ctypes.byref(info)):
            error = ctypes.get_last_error()
            if error == ERROR_CANCELLED:
                msg = "The UAC prompt was declined"
                raise BrokerError(msg)
            self._fail("start the broker", error)
        if not info.hProcess:
            msg = "The elevated process handle is missing"
            raise BrokerError(msg)
        handle = int(info.hProcess)
        return StartedProcess(handle=handle, pid=int(self._kernel32.GetProcessId(handle)))

    def wait_process(self, process: int, timeout_ms: int) -> int | None:
        """Wait for a process; return its exit code, or None on timeout."""
        if self._kernel32.WaitForSingleObject(process, timeout_ms) != WAIT_OBJECT_0:
            return None
        code = ctypes.wintypes.DWORD()
        self._kernel32.GetExitCodeProcess(process, ctypes.byref(code))
        return int(code.value)

    def open_process(self, pid: int) -> int:
        """Open a process for SYNCHRONIZE and limited queries (tests)."""
        handle = self._kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)
        if not handle:
            self._fail(f"open process {pid}")
        return int(handle)

    def close(self, handle: int) -> None:
        """Close a handle; ignore an already-closed one."""
        self._kernel32.CloseHandle(handle)

    # Identity and folders

    def current_user_sid(self) -> str:
        """Return the current process user's SID string."""
        token = ctypes.wintypes.HANDLE()
        if not self._advapi32.OpenProcessToken(
            self._kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
        ):
            self._fail("open the process token")
        try:
            size = ctypes.wintypes.DWORD()
            self._advapi32.GetTokenInformation(token, TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            if not self._advapi32.GetTokenInformation(
                token, TOKEN_USER_CLASS, buffer, size, ctypes.byref(size)
            ):
                self._fail("read the token user")
            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.wintypes.LPVOID))[0]
            text = ctypes.wintypes.LPWSTR()
            if not self._advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                self._fail("format the user SID")
            try:
                return str(text.value)
            finally:
                self._kernel32.LocalFree(text)
        finally:
            self._kernel32.CloseHandle(token)

    def known_folder(self, folder_id: str) -> str:
        """Return a known folder path from the shell, not from env vars."""
        guid = GUID()
        if self._ole32.CLSIDFromString(folder_id, ctypes.byref(guid)) != 0:
            msg = f"Bad known folder id {folder_id}"
            raise BrokerError(msg)
        path = ctypes.wintypes.LPWSTR()
        result = self._shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path))
        try:
            if result != 0 or path.value is None:
                msg = f"Known folder {folder_id} is unavailable (HRESULT {result:#x})"
                raise BrokerError(msg)
            return str(path.value)
        finally:
            self._ole32.CoTaskMemFree(path)

    # Internals

    def _overlapped(self) -> tuple[OVERLAPPED, int]:
        """Return an OVERLAPPED with a fresh manual-reset event."""
        event = self._kernel32.CreateEventW(None, True, False, None)
        if not event:
            self._fail("create an event")
        overlapped = OVERLAPPED()
        overlapped.hEvent = event
        return overlapped, int(event)

    def _wait_io(  # noqa: PLR0913 - every argument is part of one overlapped wait
        self,
        pipe: int,
        overlapped: OVERLAPPED,
        event: int,
        process: int | None,
        timeout_ms: int,
        what: str,
    ) -> int:
        """Wait for overlapped I/O, a process exit, or a timeout; return bytes moved."""
        handles = [event] if process is None else [event, process]
        array = (ctypes.wintypes.HANDLE * len(handles))(*handles)
        waited = self._kernel32.WaitForMultipleObjects(len(handles), array, False, timeout_ms)
        if waited != WAIT_OBJECT_0:
            self._kernel32.CancelIoEx(pipe, ctypes.byref(overlapped))
            moved = ctypes.wintypes.DWORD()
            self._kernel32.GetOverlappedResult(
                pipe, ctypes.byref(overlapped), ctypes.byref(moved), True
            )
            reason = "timed out" if waited == WAIT_TIMEOUT else "the broker exited"
            msg = f"Broker pipe {what} failed: {reason}"
            raise BrokerError(msg)
        moved = ctypes.wintypes.DWORD()
        if not self._kernel32.GetOverlappedResult(
            pipe, ctypes.byref(overlapped), ctypes.byref(moved), False
        ):
            error = ctypes.get_last_error()
            if error == ERROR_BROKEN_PIPE:
                return 0
            if error != ERROR_MORE_DATA:
                self._fail(f"complete the pipe {what}", error)
        return int(moved.value)

    @staticmethod
    def _fail(action: str, error: int | None = None) -> None:
        """Raise a BrokerError for the last Win32 error."""
        code = ctypes.get_last_error() if error is None else error
        msg = f"Could not {action}: {ctypes.FormatError(code).strip()} (error {code})"
        raise BrokerError(msg)

    def _declare(self) -> None:
        """Declare argument and return types so handles keep their width."""
        k, a, s, o = self._kernel32, self._advapi32, self._shell32, self._ole32
        handle, dword, boolean = ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD, ctypes.wintypes.BOOL
        k.CreateNamedPipeW.restype = handle
        k.CreateNamedPipeW.argtypes = (
            ctypes.wintypes.LPCWSTR,
            dword,
            dword,
            dword,
            dword,
            dword,
            dword,
            ctypes.wintypes.LPVOID,
        )
        k.CreateFileW.restype = handle
        k.CreateFileW.argtypes = (
            ctypes.wintypes.LPCWSTR,
            dword,
            dword,
            ctypes.wintypes.LPVOID,
            dword,
            dword,
            handle,
        )
        k.ConnectNamedPipe.argtypes = (handle, ctypes.wintypes.LPVOID)
        k.ConnectNamedPipe.restype = boolean
        k.ReadFile.argtypes = (
            handle,
            ctypes.wintypes.LPVOID,
            dword,
            ctypes.wintypes.LPVOID,
            ctypes.wintypes.LPVOID,
        )
        k.ReadFile.restype = boolean
        k.WriteFile.argtypes = (
            handle,
            ctypes.wintypes.LPCVOID,
            dword,
            ctypes.wintypes.LPVOID,
            ctypes.wintypes.LPVOID,
        )
        k.WriteFile.restype = boolean
        k.GetOverlappedResult.argtypes = (
            handle,
            ctypes.wintypes.LPVOID,
            ctypes.wintypes.LPVOID,
            boolean,
        )
        k.GetOverlappedResult.restype = boolean
        k.CancelIoEx.argtypes = (handle, ctypes.wintypes.LPVOID)
        k.CreateEventW.restype = handle
        k.CreateEventW.argtypes = (
            ctypes.wintypes.LPVOID,
            boolean,
            boolean,
            ctypes.wintypes.LPCWSTR,
        )
        k.WaitForMultipleObjects.argtypes = (dword, ctypes.wintypes.LPVOID, boolean, dword)
        k.WaitForMultipleObjects.restype = dword
        k.WaitForSingleObject.argtypes = (handle, dword)
        k.WaitForSingleObject.restype = dword
        k.GetExitCodeProcess.argtypes = (handle, ctypes.wintypes.LPVOID)
        k.GetNamedPipeClientProcessId.argtypes = (handle, ctypes.wintypes.LPVOID)
        k.GetNamedPipeClientProcessId.restype = boolean
        k.GetProcessId.argtypes = (handle,)
        k.GetProcessId.restype = dword
        k.OpenProcess.argtypes = (dword, boolean, dword)
        k.OpenProcess.restype = handle
        k.CloseHandle.argtypes = (handle,)
        k.LocalFree.argtypes = (ctypes.wintypes.LPVOID,)
        k.GetCurrentProcess.restype = handle
        a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
            ctypes.wintypes.LPCWSTR,
            dword,
            ctypes.wintypes.LPVOID,
            ctypes.wintypes.LPVOID,
        )
        a.OpenProcessToken.argtypes = (handle, dword, ctypes.wintypes.LPVOID)
        a.GetTokenInformation.argtypes = (
            handle,
            ctypes.c_int,
            ctypes.wintypes.LPVOID,
            dword,
            ctypes.wintypes.LPVOID,
        )
        a.ConvertSidToStringSidW.argtypes = (ctypes.wintypes.LPVOID, ctypes.wintypes.LPVOID)
        s.ShellExecuteExW.argtypes = (ctypes.wintypes.LPVOID,)
        s.ShellExecuteExW.restype = boolean
        s.SHGetKnownFolderPath.argtypes = (
            ctypes.wintypes.LPVOID,
            dword,
            handle,
            ctypes.wintypes.LPVOID,
        )
        s.SHGetKnownFolderPath.restype = ctypes.c_long
        o.CLSIDFromString.argtypes = (ctypes.wintypes.LPCWSTR, ctypes.wintypes.LPVOID)
        o.CLSIDFromString.restype = ctypes.c_long
        o.CoTaskMemFree.argtypes = (ctypes.wintypes.LPVOID,)
