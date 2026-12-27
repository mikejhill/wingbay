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

# ADR-0007: Run Mutation Testing on Linux with a PR Diff Run and an 80% Floor

## Context and Problem Statement

Coverage shows which lines run, not whether the tests would notice a wrong result. The routing rules and the broker protocol validation are where a silent wrong result costs the most: an item routed to the wrong identity, or a malformed plan accepted. This decision covers mutation testing of the rules in every feature (`source_paths` in `[tool.mutmut]`), the broker protocol included, with mutmut.

## Decision Drivers

- The tool must run in CI without blocking merges or releases.
- mutmut forks worker processes and runs only on POSIX systems.
- The mutated code must be pure, so it runs the same on Linux as on Windows ([ADR-0029](0029-divide-code-by-feature.md)).

## Considered Options

1. mutmut on Linux: an advisory run on each pull request's changed lines, and a scheduled full run with an 80% score floor that opens an issue when the score falls below it.
2. mutmut on Linux as a required pull request check.
3. No mutation testing; rely on coverage and review.

## Decision Outcome

Chosen option: "Linux, advisory PR diff run, scheduled full run, 80% floor", because it gives feedback on changed code without blocking merges (driver 1), runs where mutmut works (driver 2), and targets only the pure modules (driver 3).

### Consequences

- **Good**: Weak tests for routing and protocol rules show up as surviving mutants with file and line.
- **Good**: The floor only rises: when the full score clears it by a margin, automation proposes a higher floor.
- **Bad**: Adapters, the TUI, and PowerShell code are not mutation-tested.
- **Bad**: A full run is slow, so problems surface on the schedule, not on the pull request that caused them, unless the diff run catches them.
- **Neutral**: A crashed or incomplete run is reported as an execution failure, never as a score.

### Confirmation

`[tool.mutmut]` in `pyproject.toml` limits the paths; `uv run --group mutation poe mutate` runs it locally on Linux or WSL. `.github/workflows/mutation.yml` runs it weekly and on demand, `mutation-pr.yml` reports survivors in changed core modules on pull requests, and `mutation-floor.yml` stops a pull request from lowering `.mutation-floor` without the `floor-decrease` label. The first full run scored 81.2%.

## Options Detail

### Advisory PR Diff Run Plus Scheduled Full Run

- **Good**: Fast feedback on changed lines; full picture on a schedule.
- **Bad**: Needs automation to open issues and ratchet the floor.

### Required PR Check

- **Good**: No surviving mutant merges unnoticed.
- **Bad**: Slow and occasionally flaky; would block merges, which fails driver 1.

### No Mutation Testing

- **Good**: No extra CI time.
- **Bad**: Test strength in the most safety-relevant rules stays unmeasured.
