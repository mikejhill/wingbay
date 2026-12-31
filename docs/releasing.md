---
type: guide
status: active
authority: informative
criticality: normal
review:
  status: unreviewed
---

# Releasing

Releases are automated with Release Please from Conventional Commits on `main`. Each release's wheel and source archive are attached to its GitHub release and published to [PyPI](https://pypi.org/project/wingbay/) ([ADR-0017](decisions/0017-publish-releases-to-pypi-with-trusted-publishing.md)).

> [!NOTE]
> The release workflow acts as the owner's release GitHub App: repository variable `RELEASE_APP_CLIENT_ID` and secret `RELEASE_APP_PRIVATE_KEY` in the `main` environment, which only the `main` branch can use. The App is required (the default identity of the shared `mikejhill/workflows` Release Please workflow, which `release.yml` calls): without its token the Release job fails, because a release pull request opened with the workflow token would start no checks. Installing the App and storing its key are steps for the repository owner: confirm the `main` environment allows only the `main` branch before storing the key, and set `RELEASE_APP_CLIENT_ID` last. A missing variable or key fails the token step, and Release Please does not run.

## How a Release Happens

1. Contributors merge pull requests into `main` with squash merge. Each pull request title is a Conventional Commit, so each commit on `main` is one too.
2. Release Please reads the commits since the last release and opens or updates a release pull request. It bumps the version in `pyproject.toml` and writes `CHANGELOG.md`.
3. The release pull request runs the same required checks as any other pull request.
4. Merging the release pull request tags the commit (`v<version>`) as the release App and creates a draft GitHub release.
5. The App's tag push starts the release workflow (`.github/workflows/release.yml`) on the tag. It checks that the tag is a SemVer tag on `main` with a GitHub release, waits for `main`'s CI run on exactly the tagged commit and stops unless it passed, then builds the wheel and source archive with `uv build`, checks that the source archive uses the pax tar format PyPI requires (`scripts/check_sdist.py`) and that both carry the tag's version, installs the wheel on Windows and checks `wingbay --version`, attests build provenance, attaches the files, and publishes the release. Then the `pypi` job uploads the same files to PyPI with trusted publishing and PEP 740 attestations. Runs on `main` only run Release Please; they never build or publish.

## Repository Setup

- **Release tags**: version tags `v*` cannot be moved or deleted ([tags.json](../.github/rulesets/tags.json)), and only the release App may create them. A tag run loads `release.yml` from the tagged commit, so the creation rule is what keeps tag runs to commits the App released.
- **Recovery, CI**: a release that stopped because CI failed for a temporary reason needs CI's failed jobs rerun first, then its own (`gh run rerun <run-id> --failed`). If the commit has no CI run, start one with `gh workflow run ci.yml --ref vX.Y.Z`.
- **Recovery, first choice**: rerun the publish job of the release's original tag run, which also reruns the `pypi` job: `gh run rerun --job <job-id>`, with the ID of **Attest, attach, and publish the release** from `gh run view <run-id> --json jobs`. It publishes the files that run built, so they match the GitHub release exactly. It works while the run's `release-files` artifact exists (30 days).
- **Recovery, after that**: dispatch the workflow on its tag: `gh workflow run release.yml --ref vX.Y.Z`. A rebuild can differ from the attached files, for example after a build tool update; the run then stops before PyPI, and the fix is a new patch release. It rebuilds the tagged commit, keeps files already attached, stops if a rebuilt file differs, and uploads to PyPI only the files PyPI does not have yet (`skip-existing`). Use it to publish a release whose PyPI upload was skipped or failed, if its tag's `release.yml` has the `pypi` job; `v0.5.1` and earlier tags do not, so they stay on GitHub only. A dispatch runs the `release.yml` stored at the tag. Tags with the `tags: ['v*']` trigger, and earlier tags (`v0.2.0` through `v0.5.1`, whose workflow also builds a dispatched tag), all support it. Only tags pushed with this trigger start a run on their own. If the tagged source or build is at fault, fix it on `main` and ship a new patch release instead.
- **PyPI**: the `pypi` job uses trusted publishing (OIDC); no API token is stored. It needs:
  - a PyPI trusted publisher (a pending publisher before the first upload) for owner `mikejhill`, repository `wingbay`, workflow `release.yml`, and environment `pypi`;
  - the GitHub environment `pypi`, whose deployment policy admits only tags matching `v*`;
  - repository variable `PYPI_ENABLED` set to `true`. Without it the job is skipped and the GitHub release still publishes.
- **Auto-merge**: before setting the repository variable `RELEASE_AUTO_MERGE` to `true`, add a **Release branch writer** ruleset that lets only the release App create or update `release-please--branches--*`. Auto-merge checks the release pull request's head only when it is armed; without the ruleset, a later push by any writer can merge.

## Version Rules

Wingbay follows semantic versioning, driven by commit types. The pre-1.0 column assumes Release Please's `bump-minor-pre-major` option:

| Commit | Version change (before 1.0) | Version change (1.0 and later) |
| --- | --- | --- |
| `fix:` | Patch | Patch |
| `feat:` | Minor | Minor |
| `feat!:` or a `BREAKING CHANGE:` footer | Minor | Major |
| `docs:`, `test:`, `refactor:`, `chore:`, `ci:`, `style:` | None | None |

A change to the CLI exit codes, a removed CLI option, or a change to the settings file format is a breaking change ([ADR-0008](decisions/0008-define-stable-cli-exit-codes.md)).

## Before 1.0

- Complete the manual check of the broker's parent-process verification under real UAC (spike S3), recorded in [security.md](security.md#residual-risks).

## Install a Release

Users install from PyPI with `uv tool install wingbay` (or `pipx install wingbay`) and upgrade with `wgb self-upgrade`; see the [root README](../README.md#quick-start). Never tell a user to install `wingbay==<version>`: uv keeps that version as a pin ([ADR-0031](decisions/0031-clear-an-exact-version-pin-on-self-upgrade.md)).
