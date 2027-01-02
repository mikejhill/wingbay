---
type: reference
status: active
authority: normative
criticality: normal
review:
  status: unreviewed
---

# Testing

`uv run poe check` is the gate for every change: format check, lint, strict type check, import contracts, and the default test suite with a 90% branch-coverage floor. The other layers run with their own tasks.

> [!WARNING]
> **Only the end-to-end tests change real packages, and only when asked with `WINGBAY_E2E_INSTALL=1`.** Unit, property, contract, and UX tests use `wingbay.demo`. Integration tests only read from WinGet. The Windows pipe tests run the broker in dry-run mode, or with a program that only waits in place of WinGet. Any other test that could change the PC is a bug.

## Layers

| Layer | Location | Command | What it proves |
| --- | --- | --- | --- |
| Unit | `tests/unit/` | `uv run poe test` | Router, planner, selection, executor, service, settings, CLI, and protocol behavior, one behavior per test. |
| Property | Alongside the unit tests | `uv run poe test` | Hypothesis properties: plan ordering and seq invariants, routing totality over every fact combination, `DisplayText.clean` never passing a control character, and protocol parsing never accepting a malformed message. |
| Boundaries | `tests/contract/test_boundaries.py` | `uv run poe test` | The CLI and the TUI use no adapter, which the import contracts cannot see ([ADR-0029](decisions/0029-divide-code-by-feature.md)). |
| Contract vectors | Shared vector files, read by pytest and by Pester | `uv run poe test`, `uv run poe pester` | `wingbay.broker.core.protocol` and `broker.ps1` accept and reject exactly the same plans and messages. |
| Pester | PowerShell tests for `bridge.ps1` and `broker.ps1` | `uv run poe pester` | Broker classes (validator, argument builder, environment guard) and bridge request handling, dot-sourced without running `Main`. |
| Windows pipe security | `tests/windows/test_broker_pipe.py` (markers `windows`, `security`) | `uv run poe test` on Windows | The real launcher and a real named pipe against the broker run without elevation through `tests/harness/broker-harness.ps1`: hash mismatch refused, wrong client pid refused, a server that is not the parent refused, sources outside the allowlist refused, runs outside the frozen plan refused, each seq runs at most once, an interrupt makes the broker end its command (a program that only waits stands in for WinGet), and a second pipe instance with the same name fails. |
| UX (Pilot) | `tests/ux/test_ux_contract.py` (marker `ux`) | `uv run poe test` | Each promise in the [UX contract](design/ux-contract.md), driven through Textual's Pilot against the fake backend. |
| Snapshots | `tests/snapshots/` | `uv run poe test`; update with `uv run poe snap` | TUI screens in every theme at 100x24 and 160x48. Review regenerated SVGs in the diff. |
| Benchmarks | `tests/benchmarks/` (marker `benchmark`) | `uv run poe bench` | Performance budgets such as first frame and filter latency. Excluded from the default run. |
| Integration | `tests/integration/` (marker `integration`) | `uv run poe integration` | Read-only calls against the real WinGet and module on a Windows machine: bridge hello, list, search, and facts. Excluded from the default run. |
| End to end | `tests/e2e/` (marker `e2e`) | `uv run poe e2e` | CPU and time budgets against the real WinGet: bridge idle CPU and listing. With `WINGBAY_E2E_INSTALL=1` it also installs and removes `jqlang.jq` 1.8.1 ([ADR-0013](decisions/0013-use-jq-as-the-end-to-end-test-package.md)); the `e2e` CI job does so on every pull request and publishes `reports/perf.json`. Excluded from the default run. |
| Real packages | `tests/e2e/test_real_packages.py` (marker `e2e`) | `WINGBAY_E2E_INSTALL=1`, then `uv run poe e2e-packages` | The CLI and the app upgrade, pin, uninstall, and install `chmln.sd` and `sharkdp.hyperfine`, checked through `winget.exe` and the file system. With `WINGBAY_E2E_THROWAWAY=1` as well, also a setup program, and `WinDirStat.WinDirStat` through the real broker. See [Real Packages on Your PC](#real-packages-on-your-pc). |
| Release notes | `tests/e2e/test_release_notes.py` (marker `e2e`) | `uv run poe e2e` on Windows | Release notes of several versions of one real package, read through the real WinGet. Read-only. |
| Self-upgrade | `tests/e2e/test_self_upgrade.py` (marker `e2e`) | `uv run poe e2e` on Windows | `wgb self-upgrade` replaces its own running launcher with the real uv, waits for another open Wingbay, and returns when done ([ADR-0027](decisions/0027-upgrade-wingbay-in-the-same-terminal.md)). Two builds of the checkout go through temporary uv folders; an installed Wingbay is not touched. With `WINGBAY_E2E_THROWAWAY=1`, also that a yes to its question updates an outdated broker. |
| Mutation | `source_paths` in `[tool.mutmut]`: the rules of every feature | `uv run --group mutation poe mutate` (Linux or WSL) | The tests of the rules catch injected faults. Floor 80%; see [ADR-0007](decisions/0007-run-mutation-testing-on-linux-with-80-percent-floor.md). |

Benchmarks, integration, and end-to-end tests are excluded from the default run; run them with their own tasks before a release.

## Real Packages on Your PC

The real-package tests are safe on a PC in use ([ADR-0028](decisions/0028-test-real-packages-on-a-pc-in-use.md)). They change portable packages only, so no installer runs and no UAC prompt shows. From a checkout, in PowerShell:

```powershell
$env:WINGBAY_E2E_INSTALL = '1'
uv run poe e2e-packages
```

- A test skips, and says so, when one of its packages is already installed.
- It removes what it installed, also when it fails, and checks that every other package and pin is still there.
- It checks each plan first and stops before anything that would show a UAC prompt.
- Do not install or remove other packages while it runs.

> [!CAUTION]
> Do not set `WINGBAY_E2E_THROWAWAY` on a PC in use. Those tests run setup programs, which can ask for administrator approval, and install and remove the broker.

## Defaults

- `pytest` runs with `--strict-markers`, `--strict-config`, `--import-mode=importlib`, random order (`pytest-randomly`), and `-m "not integration and not benchmark and not e2e"`.
- `xfail_strict = true`: an expected failure that passes fails the suite.
- Coverage is branch coverage over `wingbay`, with `fail_under = 90`.
- Tests marked `windows` need Windows APIs; they run on the Windows CI job.

## Writing Tests

- Name each test for the behavior it proves. UX tests use `test_ux_NN_<behavior>` so the contract row and the test match.
- Use synthetic packages (Contoso, Fabrikam, and similar fictitious publishers) from `wingbay.demo` or local builders. Never use real people, machines, or user paths in fixtures.
- Drive the core through its ports. Do not mock what the test is meant to prove.
- A change to `broker.ps1` needs `uv run poe broker-hash`; `test_packaged_hash_matches_broker_script` fails until the pinned hash matches.

The strategy and the coverage floor are recorded in [ADR-0006](decisions/0006-test-in-layers-with-90-percent-coverage-floor.md).
