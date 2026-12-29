# Rulesets

These files are copies of the repository's active rulesets, so a change to a rule can be reviewed and an accidental one can be undone. GitHub enforces the live rulesets, not these files: change both together.

| File | What it enforces |
| --- | --- |
| [main.json](main.json) | `main` changes only through squash-merged pull requests with resolved review threads, linear history, and the required checks `CI passed`, `security / pass`, `PR title`, and `mutation-floor`. No force pushes or deletion. |
| [codeql.json](codeql.json) | A pull request into `main` cannot merge while CodeQL reports an open alert of any severity, or has no result for it. |
| [tags.json](tags.json) | Release tags (`v*`) cannot be moved or deleted. |
| [release-tag-creation.json](release-tag-creation.json) | Only the release App can create `v*` tags. |
| [release-branch-writer.json](release-branch-writer.json) | Only the release App can create or update the release pull request's branch. |

Actor `6088373` is the release App, which [releasing.md](../../docs/releasing.md) describes.

List the live rulesets, then compare one with its file:

```powershell
gh api repos/mikejhill/wingbay/rulesets --jq '.[] | "\(.id) \(.name)"'
gh api repos/mikejhill/wingbay/rulesets/<id>
```

Restore a ruleset that was deleted:

```powershell
gh api -X POST repos/mikejhill/wingbay/rulesets --input .github/rulesets/main.json
```
