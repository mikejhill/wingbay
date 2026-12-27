---
type: decision
status: accepted
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0006: Test in Layers with a 90% Coverage Floor

## Context and Problem Statement

Wingbay changes software on the user's PC and includes an elevated component, but its tests must never change the packages someone uses. It also spans Python, PowerShell, a terminal UI, and Win32 named pipes. This decision covers which test layers exist, which run by default, and the coverage gate in `pyproject.toml`.

## Considered Options

1. Layered suite: unit and Hypothesis property tests, contract vectors shared by pytest and Pester, Windows pipe security tests through a non-elevated broker harness, Pilot UX tests, snapshots, benchmarks, read-only integration, opt-in end-to-end runs with a test package ([ADR-0013](0013-use-jq-as-the-end-to-end-test-package.md)), and mutation testing; a 90% branch-coverage floor on the default run.
2. Unit tests plus manual testing on a real machine, with no coverage floor.

## Decision Outcome

Chosen option: "layered suite with a 90% floor", because each layer proves a different promise that the others cannot: contract vectors keep the Python and PowerShell validators identical, the pipe tests exercise real Windows identity checks without elevation, and UX tests back each row of the [UX contract](../design/ux-contract.md). Manual testing on a real machine would risk real packages, which the project forbids.

### Consequences

- **Good**: Every UX promise and every broker refusal has an automated test; a regression fails CI.
- **Good**: Integration, benchmark, and end-to-end tests are opt-in markers, so the default run stays fast and hermetic.
- **Bad**: More suites to maintain, and the Windows-only layers need a Windows CI runner.
- **Bad**: A 90% floor can push low-value tests for trivial lines; reviewers should reject tests that assert nothing meaningful.

### Confirmation

`fail_under = 90` in `[tool.coverage.report]`; `--strict-markers` and the default `-m "not integration and not benchmark and not e2e"` in pytest options. Details in [testing.md](../testing.md).
