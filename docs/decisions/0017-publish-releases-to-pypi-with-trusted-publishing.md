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

# ADR-0017: Publish Releases to PyPI with Trusted Publishing

## Context and Problem Statement

Releases were attached to GitHub releases only. Installing or upgrading meant `uv tool install git+https://github.com/mikejhill/wingbay` or a wheel URL with the version spelled out, and `uv tool upgrade` could not find a newer release on its own. Testing each release took a manual reinstall. Wingbay needs a registry that `uv tool install wingbay`, `uv tool upgrade wingbay`, and `pipx` understand, published from the release workflow without a long-lived secret. This decision covers the `pypi` job in `.github/workflows/release.yml`, the `pypi` GitHub environment, and the install instructions in `README.md` and `docs/releasing.md`.

## Decision Drivers

- Users install and upgrade with one standard command, without knowing a version or URL.
- The files on PyPI are byte-identical to the files attached to the GitHub release, built once from the tagged commit and verified on Windows first.
- No long-lived publishing credential exists anywhere: a leaked token must not be able to publish.
- A release whose upload was skipped or failed can be published later without a new version.

## Considered Options

1. Publish to PyPI from the tag run with trusted publishing (OIDC).
2. Publish to PyPI with an API token stored as an environment secret.
3. Stay on GitHub releases only.

## Decision Outcome

Chosen option: "publish to PyPI from the tag run with trusted publishing", because it gives standard install and upgrade commands with no stored credential, and it reuses the files the tag run already built, verified, and attested.

- The `pypi` job runs after the GitHub release is published and uploads the `release-files` artifact with `pypa/gh-action-pypi-publish`, with PEP 740 attestations.
- It runs in the `pypi` environment, whose deployment policy admits only `v*` tags, and holds only `id-token: write`. PyPI's trusted publisher names this repository, `release.yml`, and that environment.
- Repository variable `PYPI_ENABLED` turns the job on, so the workflow can merge before the trusted publisher exists.
- `skip-existing` makes recovery idempotent: a rerun uploads only the files PyPI lacks. Rerunning the original tag run's publish job reuses its files; a dispatch on the tag rebuilds them and stops if they differ ([releasing](../releasing.md#repository-setup)).

### Consequences

- **Good**: `uv tool install wingbay` and `uv tool upgrade wingbay` work, and so does `pipx`.
- **Good**: No token to rotate or leak; publishing is tied to this workflow, the `pypi` environment, and release tags.
- **Bad**: PyPI versions are permanent: a bad release cannot be replaced, only yanked and followed by a patch release.
- **Bad**: The README is also PyPI's project page, so its links and images must be absolute URLs.
- **Neutral**: A dispatch runs the `release.yml` stored at the tag, so `v0.5.1` and earlier releases stay on GitHub only; the first PyPI version is the next release.

### Confirmation

The `pypi` job's success on the first release after `PYPI_ENABLED` is set, and the project page at <https://pypi.org/project/wingbay/> showing that version with its attestations. `uvx twine check --strict` in the build job checks the metadata and README rendering on every release.

## More Information

- Alternative 2 was rejected because a stored token works from any workflow or machine that obtains it, and it needs rotation.
- Alternative 3 was rejected because every install and upgrade needs a URL or version typed by hand.
- **Re-evaluate when**: Wingbay is also published to WinGet itself, or PyPI's trusted publishing changes its requirements.
