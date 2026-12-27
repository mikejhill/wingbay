---
type: decision
status: accepted
authority: informative
criticality: low
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0000: Record Architecture Decisions in docs/decisions

## Context and Problem Statement

Wingbay makes several decisions that are hard to reverse and easy to question later: an elevated broker, a dependency on internal objects of a Microsoft module, Windows PowerShell 5.1 instead of PowerShell 7, and stable CLI exit codes. Without a record, the reasons behind them live only in commit messages and spike scripts. This applies to the whole repository.

## Considered Options

1. Architecture decision records (ADRs) in `docs/decisions/`, one Markdown file per decision.
2. Rationale in code comments and pull request descriptions only.

## Decision Outcome

Chosen option: "ADRs in `docs/decisions/`", because the decisions above span several modules and outlive any single pull request, and reviewers need one place to find the forces and rejected options.

### Consequences

- **Good**: A contributor can find why the broker exists, or why 5.1 is used, without reading spike scripts or old pull requests.
- **Good**: Reversing a decision requires a new superseding ADR, which keeps the old rationale visible.
- **Bad**: Each significant change carries the extra work of writing or updating an ADR.

## More Information

- Format: the full or minimal template with YAML lifecycle metadata. Files are `NNNN-title-with-dashes.md`, numbered in order.
- Status starts as `proposed` unless the maintainer has already made the decision. Only the maintainer, or someone the maintainer delegates it to, changes it to `accepted`, `rejected`, or `superseded`.
- Index: [README.md](README.md).
