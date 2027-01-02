"""A stand-in for bridge.ps1: speaks the same JSON-lines protocol.

Usage: python bridge_stub.py MODE, where MODE is one of
ok, old-module, start-error, bad-protocol, crash, hang, noisy.
"""

from __future__ import annotations

import json
import sys
import time

MODE = sys.argv[1] if len(sys.argv) > 1 else "ok"
INSTALLED = [
    {"id": "Contoso.Widget", "name": "Contoso Widget", "installed": "1.0", "available": "2.0",
     "source": "winget"},
    {"id": "ARP\\Machine\\X64\\Fabrikam", "name": "Fabrikam\x1b[31m Tool", "installed": "3.1",
     "available": None, "source": ""},
    {"id": "", "name": "nameless"},
    "not a row",
]  # fmt: skip
FACTS = {
    "id": "Contoso.Widget",
    "source": "winget",
    "installedScope": "System",
    "installedType": "msi",
    "elevation": "ElevatesSelf",
    "scope": "System",
    "installerType": "Wix",
    "nestedType": "Unknown",
}


def send(message: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def hello() -> dict[str, object]:
    result: dict[str, object] = {"protocol": 2, "ps": "5.1", "module": "1.28.240", "error": None}
    if MODE == "old-module":
        result["module"] = "1.9.0"
    if MODE == "start-error":
        result["module"] = None
        result["error"] = "Microsoft.WinGet.Client is not installed"
    if MODE == "bad-protocol":
        result["protocol"] = 9
    return result


def answer(request: dict[str, object]) -> object:  # noqa: C901, PLR0911 - one branch per op
    op = request.get("op")
    if op == "hello":
        return hello()
    if op == "list":
        return INSTALLED
    if op == "installed":
        return [{"version": "1.0"}, {"version": None}, 7]
    if op == "search":
        source = "msstore" if request.get("remote") else "winget"
        return [{"id": f"Contoso.{request['query']}", "name": "Found", "available": None,
                 "source": source}]  # fmt: skip
    if op == "facts":
        return [FACTS, {"id": None}, 7]
    if op == "versions":
        return [{"id": "Contoso.Widget", "version": "2.0"}, {"id": None}, 7]
    if op == "details":
        if request.get("packageId") == "Contoso.Malformed":
            return [1]
        return {"description": "A widget.", "publisher": "Contoso", "homepage": None,
                "license": "MIT"}  # fmt: skip
    if op == "releases":
        return [{"version": "2.0"}, {"version": "1.5"}, {"version": None}, 7]
    if op == "releaseNotes":
        if request.get("packageId") == "Contoso.Malformed":
            return [1]
        text = "Fixed a crash.\r\n\x1b[31m- Faster."
        return {"version": request["version"] or "2.0", "notes": text, "url": ""}
    if op == "error":
        msg = "simulated failure"
        raise RuntimeError(msg)
    return None


def main() -> None:
    for line in sys.stdin:
        request = json.loads(line)
        if MODE == "crash" and request.get("op") == "list":
            sys.stderr.write("fatal: catalog unavailable\n")
            sys.exit(1)
        if MODE == "hang" and request.get("op") == "list":
            time.sleep(60)
        if MODE == "noisy":
            sys.stdout.write("WARNING: not json\n")
            send({"id": -5, "ok": True, "result": "stale"})
        try:
            send({"id": request["id"], "ok": True, "result": answer(request)})
        except RuntimeError as err:
            send({"id": request["id"], "ok": False, "error": str(err)})
        if request.get("op") == "quit":
            return


if __name__ == "__main__":
    main()
