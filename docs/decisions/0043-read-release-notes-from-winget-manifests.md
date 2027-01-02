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

# ADR-0043: Read Release Notes from WinGet Manifests

## Context and Problem Statement

Deciding whether to apply an update needs to know what it changes. Wingbay showed only the two version numbers, so the user had to find the changelog on the web. Where should Wingbay read release notes, and for which versions?

## Decision Drivers

- The answer is one key away from the package.
- An update that skips versions shows the changes of all of them.
- No new hosts to contact, and no guessing which page belongs to a package.
- Browsing the grid stays as fast as before.

## Considered Options

- The release notes and link in each version's WinGet manifest.
- The project's GitHub releases, found from its homepage.
- Only a link to the release page.

## Decision Outcome

Chosen option: "The release notes and link in each version's WinGet manifest", because WinGet already provides them through the API the bridge uses, for any source and without another service.

- The details dialog (`d`) shows them in a Release Notes section, so there is no new key.
- It covers every version after the installed one up to the update, newest first, at most ten. The rest are counted in one line.
- The dialog reads one version per request when it opens, so other reads run in between and closing it stops the rest.

### Consequences

- Good, because the notes come from the same manifest as the installer.
- Good, because a multi-version update does not hide the changes in the middle.
- Bad, because notes are optional in a manifest: many packages have none, and the dialog can only say so.
- Bad, because whoever submits a manifest writes its notes. They are shown as the submitter's text, without escape sequences.

### Confirmation

UX-53 in `docs/design/ux-contract.md`, with its tests, and `tests/e2e/test_release_notes.py` against the real WinGet in CI.

## Options Detail

### GitHub Releases

- Good, because it covers projects whose manifests carry no notes.
- Bad, because it works only for projects on GitHub, needs the right repository and tag to be guessed, and is rate-limited without an account.

### Only a Link

- Good, because it needs the least code.
- Bad, because it leaves the terminal, and an update over several versions needs several pages.

## More Information

ADR-0002 (the WinGet API through the module), ADR-0015 (the details dialog), UX-27.
