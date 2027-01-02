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

# ADR-0042: Show the Download Site Beside the Publisher

## Context and Problem Statement

Before installing a package, a user wants to know with reasonable confidence that it is the publisher's own, for example that an AWS CLI package really comes from Amazon. Anyone can submit a manifest to the community repository, and its publisher, homepage, and ID are text the submitter wrote. Which evidence can Wingbay show without implying more certainty than there is?

## Decision Drivers

- The evidence is hard to fake, and available before anything is installed.
- Wingbay never claims a verification that nobody did (P4).
- Wingbay does not download or verify installers itself (P5).
- Browsing stays fast.

## Considered Options

- Show the publisher, and the site the installer comes from.
- Show the publisher alone.
- Download the installer and check its digital signature.
- Mark packages as verified from a list Wingbay keeps.

## Decision Outcome

Chosen option: "Show the publisher, and the site the installer comes from", because the site is the only fact in a manifest that decides what runs: WinGet downloads from it and checks the file against the manifest's hash. Microsoft's validation also checks submissions for an unexpected download domain.

- The package line under the grid shows the publisher, which its background read already returns. The grid gets no publisher column: a search leaves out everything that needs a manifest, to stay fast.
- The details show the download site under the publisher, and one line that says WinGet does not verify the name.
- Only the host is shown, because the rest of an address can be made to look like another site. On a host that serves anyone's files, such as GitHub, the owner is shown too. International names are shown encoded, so look-alike letters stand out.
- The COM API does not expose installer addresses, so the site comes from `winget show`, as dependencies do (ADR-0022), and only when the details open.
- Microsoft Store packages say "Microsoft Store" and carry no note, because their publishers have Store accounts.
- Wingbay does not judge whether the site fits the publisher. A wrong "looks official" is worse than none.

### Consequences

- **Good**: A user can compare two facts and decide, for any package, before queueing it.
- **Bad**: The user has to know the publisher's site. A content delivery host that names nobody tells little.
- **Bad**: In a display language other than English, the site cannot be read, and the details say so.

### Confirmation

UX-27 and UX-52 in `docs/design/ux-contract.md`, and `tests/unit/test_download_site.py`.

## Pros and Cons of the Options

### Show the publisher alone

- **Good**: It needs no extra read.
- **Bad**: It is the submitter's claim, shown as if it were a fact.

### Download the installer and check its digital signature

- **Good**: A valid signature is the strongest evidence of who made the file.
- **Bad**: It needs the whole download before the user has decided, and makes Wingbay handle installers, which P5 rules out. Many genuine installers are unsigned.

### Mark packages as verified from a list Wingbay keeps

- **Bad**: Wingbay would vouch for packages it cannot check, and the list would go stale.

## More Information

ADR-0022 (reading manifests), [WinGet manifest validation](https://learn.microsoft.com/windows/package-manager/package/repository), UX-27, UX-52.
