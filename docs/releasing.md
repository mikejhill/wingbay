---
type: guide
status: draft
authority: informative
criticality: normal
review:
  status: unreviewed
---

# Releasing

Releases are automated with Release Please from Conventional Commits on `main`. Wheels and source archives are attached to GitHub releases only; WinGBay is not published to PyPI.

> [!NOTE]
> The release workflow needs a `RELEASE_PLEASE_TOKEN` repository secret: a fine-grained token for this repository with read and write access to Contents, Pull requests, and Issues (a GitHub App token can replace it once one is set up). Without it, Release Please falls back to the workflow token, and the checks on its release pull request never start, so the release cannot be merged. Creating the token is a step for the repository owner.

## How a Release Happens

1. Contributors merge pull requests into `main` with squash merge. Each pull request title is a Conventional Commit, so each commit on `main` is one too.
2. Release Please reads the commits since the last release and opens or updates a release pull request. It bumps the version in `pyproject.toml` and writes `CHANGELOG.md`.
3. The release pull request runs the same required checks as any other pull request.
4. Merging the release pull request tags the commit (`v<version>`) and creates a draft GitHub release.
5. The release workflow (`.github/workflows/release.yml`) builds the wheel and source archive with `uv build`, checks that both carry the tag's version, installs the wheel on Windows and checks `wingbay --version`, attests build provenance, attaches the files, and publishes the release.

## Version Rules

WinGBay follows semantic versioning, driven by commit types. The pre-1.0 column assumes Release Please's `bump-minor-pre-major` option:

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

Users install a release wheel with uv; see the [root README](../README.md#quick-start).
