import sys, os, tempfile, subprocess, time, ctypes
from pathlib import Path
sys.path.insert(0, os.getcwd()); sys.path.insert(0, "diag/src")
from holdit import handles, attempt, k
from tests.e2e import test_self_upgrade as t
from wingbay.relay import ProcessTree
f = getattr(t.tool, "__wrapped__", None) or t.tool._get_wrapped_function()
def holders(name):
    snap = ProcessTree._snapshot()
    for pid, (pp, n) in snap.items():
        try:
            for h, p in handles(pid):
                if name in p: print("  HOLDER", pid, "parent", pp, n, h, p)
        except Exception as e: pass
def watch(label, exe, secs):
    t0 = time.time(); last = None
    while time.time() - t0 < secs:
        new = str(exe) + ".y.old"
        try: os.rename(exe, new); os.rename(new, exe); r = "OK"
        except OSError as e: r = f"ERR {e.winerror}"
        if r != last: print(label, f"{time.time()-t0:.2f}s", r, flush=True); last = r
        time.sleep(.1)
for where in (os.environ["TEMP"], os.environ["RUNNER_TEMP"]):
    print("#####", where)
    x = f(Path(tempfile.mkdtemp(dir=where)))
    exe = x.bin / "wgb.exe"
    watch("idle", exe, 1)
    win = subprocess.Popen([str(x.prefix/"Scripts"/"python.exe"), "-c", "input()"], stdin=subprocess.PIPE)
    watch("with window", exe, 1)
    up = x.wgb("self-upgrade")
    for line in up.stdout:
        if line.startswith("Waiting"): print(line); break
    watch("waiting", exe, 3)
    holders("wgb.exe")
    for p in (up.pid, *[pid for _, pid in ProcessTree.descendants(up.pid)]): print(p, handles(p))
    win.communicate(b"\n")
    print(up.communicate()[0])
