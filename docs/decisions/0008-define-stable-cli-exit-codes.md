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

# ADR-0008: Define Stable CLI Exit Codes

## Context and Problem Statement

Scripts and schedulers drive `wingbay` without a person watching (P6). They need to tell a clean run from a partial failure, and a refused confirmation from a crash, without parsing text. This decision covers `ExitCode` in `src/wingbay/cli.py` and how the composition root maps errors to it.

## Considered Options

1. A small fixed set of codes, documented in the README and stable across releases.
2. Pass through WinGet's or the installer's exit code.
3. Only 0 for success and 1 for anything else.

## Decision Outcome

Chosen option: "a small fixed set", because a batch has many items with different WinGet codes, so no single pass-through code describes the run, and 0 or 1 alone cannot separate "some items failed" from "nothing ran because confirmation was missing".

| Code | Meaning |
| --- | --- |
| 0 | Success. |
| 1 | Error (settings, WinGet, bridge, broker, or a failed `doctor` check). |
| 2 | Usage error (argparse). |
| 3 | The run finished and some items failed or were skipped. |
| 4 | Confirmation required (`--confirm-uninstall` or `--yes` missing, or the prompt answered no); nothing changed. |
| 130 | Interrupted (Ctrl+C). |

### Consequences

- **Good**: A script can retry on 3, fix its arguments on 2 or 4, and alert on 1.
- **Good**: Per-item WinGet codes stay available in `--json` output (`exitCode`).
- **Bad**: Changing a code's meaning is a breaking change and needs a major version after 1.0 ([releasing.md](../releasing.md#version-rules)).

### Confirmation

`tests/unit/test_cli.py` asserts each code; UX-12 in the [UX contract](../design/ux-contract.md).
