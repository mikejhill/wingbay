---
type: decision
status: accepted
authority: informative
criticality: high
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0022: Plan Missing Dependencies as Their Own Steps

## Context and Problem Statement

A package's manifest can list other packages it needs. WinGet installs missing ones as part of the package's own command, under the same identity. For a user-route package whose dependency needs administrator rights, that meant a UAC prompt Review never mentioned: in one run, a user-scope package needed a runtime that was not installed, the runtime's installer asked for administrator rights, the prompt was cancelled, and the package failed with `0x8A150110`. This decision covers `src/wingbay/core/dependencies.py`, `src/wingbay/backend/manifest.py`, `src/wingbay/core/planner.py`, `src/wingbay/core/executor.py`, and the bridge's `Facts` request.

## Decision Drivers

- Every UAC prompt a run may show is visible in Review.
- The broker accepts nothing new: no new operation, argument, or message.
- A failed dependency never leaves its package half-installed or failing for an unrelated-looking reason.
- Planning stays fast enough to feel immediate.

## Considered Options

- Read dependencies with `winget show` at plan time and add each missing one as its own step.
- Mark every package that has dependencies as "may prompt", with no steps.
- Let the broker accept `--skip-dependencies` for admin-route packages.

## Decision Outcome

Chosen option: "Read dependencies with `winget show` and add each missing one as its own step", because it shows every prompt in Review, routes each dependency by its own installer facts, and needs no broker change.

- The WinGet COM API does not expose a manifest's dependencies, so they come from `winget show --exact --id <id> --version <target>`, run hidden, about half a second each, four at a time, and kept per version for the session. Dependencies of dependencies are read too, up to four levels.
- A dependency that is installed at the manifest's minimum version, or with no minimum, adds nothing. A missing one, or one older than the minimum, becomes an ordinary `install` step by exact id, routed by its own facts, ordered before the package that needs it. The bridge looks up its facts by exact id in the pre-indexed sources.
- A user-route package whose dependencies are all steps runs with `--skip-dependencies`, so WinGet does not install them again as the user. An admin-route package keeps WinGet's own handling: the broker's arguments do not change, and elevated WinGet finds the dependencies installed.
- A package runs only if every dependency step it needs succeeded without needing a restart; otherwise it is skipped and says which dependency did what.
- When a manifest cannot be read (WinGet output in another language included), a dependency is not in the catalog, or the package also needs Windows features or other dependencies WinGBay cannot plan, a user-route package is marked "may prompt" in Review. An admin-route package needs no note, because elevated WinGet installs them without another prompt.
- Removing a package that another selected package needs is a Review warning.

### Consequences

- Good, because Review shows every dependency step with its route, and the UAC prompt count includes them.
- Good, because the broker is unchanged; `broker.ps1` and its hash are the same.
- Bad, because `winget show` output is English text: other display languages lose the steps and see "may prompt" instead.
- Bad, because planning a package with dependencies costs about half a second more per manifest.

### Confirmation

`tests/unit/test_dependencies.py` covers the parser, transitive and cyclic dependencies, minimum versions, unknown manifests, both routes, the broker entry for a dependency step, and the skipped package; `tests/ux/test_ux_contract.py::test_ux_36_review_shows_dependencies_as_their_own_steps` covers Review and the run.

## Pros and Cons of the Options

### Mark packages with dependencies as "may prompt"

- Good, because it needs no new steps.
- Bad, because the prompt still comes, and the package still fails when it is cancelled.

### Let the broker accept `--skip-dependencies`

- Bad, because it widens what the elevated broker accepts, for no gain: elevated WinGet already installs dependencies without another prompt.

## More Information

ADR-0003 (the broker), ADR-0004 (routing by installer facts), ADR-0016 (run order), UX-36.
