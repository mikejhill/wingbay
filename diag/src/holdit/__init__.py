import ctypes, os, sys, subprocess, gc, io
from ctypes import wintypes as w
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.OpenProcess.restype = w.HANDLE; k.GetCurrentProcess.restype = w.HANDLE
k.DuplicateHandle.argtypes = [w.HANDLE, w.HANDLE, w.HANDLE, ctypes.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD]
k.GetFinalPathNameByHandleW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]
k.GetFileType.argtypes = [w.HANDLE]; k.CloseHandle.argtypes = [w.HANDLE]

def handles(pid):
    p = k.OpenProcess(0x40, False, pid); out = []
    for h in range(4, 8000, 4):
        d = w.HANDLE()
        if k.DuplicateHandle(p, h, k.GetCurrentProcess(), ctypes.byref(d), 0, False, 2):
            if k.GetFileType(d) == 1:
                b = ctypes.create_unicode_buffer(2000)
                k.GetFinalPathNameByHandleW(d, b, 2000, 0); out.append((h, b.value))
            k.CloseHandle(d)
    return out

def attempt(label, path):
    new = path + ".x.old"
    try:
        os.rename(path, new); os.rename(new, path); print(label, "RENAME OK", path)
    except OSError as e: print(label, "RENAME FAILED", e.winerror, path)

def main():
    exe = os.path.join(os.environ["UV_TOOL_BIN_DIR"], "holdit.exe")
    print(sys.version, sys.argv, sys.orig_argv, sys.path[:2])
    attempt("start", exe)
    chain, pid = [os.getpid()], os.getpid()
    out = subprocess.run(["powershell", "-NoProfile", "-c", "Get-CimInstance Win32_Process | % { \"$($_.ProcessId) $($_.ParentProcessId) $($_.Name)\" }"], capture_output=True, text=True).stdout
    t = {int(a): (int(b), c) for a, b, c in (l.split(" ", 2) for l in out.splitlines() if l)}
    while pid in t and len(chain) < 4: pid = t[pid][0]; chain.append(pid)
    for p in chain:
        print("==", p, t.get(p, ("", "?"))[1]); [print("  ", h) for h in handles(p)]
    attempt("tool-copy", os.path.join(sys.prefix, "Scripts", "holdit.exe"))
    attempt("tool-python", os.path.join(sys.prefix, "Scripts", "python.exe"))
    sys.stdout.flush()
