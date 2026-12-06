# Rulesets

These are the repository rulesets WinGBay is meant to run with. GitHub enforces rulesets on a private repository only with GitHub Pro or above, so they are kept here until the repository is public or on a paid plan. Until then, `main` changes only through pull requests by convention, and every pull request waits for green checks before it is merged.

- [main.json](main.json): pull requests only, squash merge, linear history, no force pushes or deletion, and the required checks `CI passed`, `PR title`, and `mutation-floor`.
- [tags.json](tags.json): release tags (`v*`) cannot be moved or deleted.

Create them with the GitHub CLI:

```powershell
gh api -X POST repos/mikejhill/wingbay/rulesets --input .github/rulesets/main.json
gh api -X POST repos/mikejhill/wingbay/rulesets --input .github/rulesets/tags.json
```

When the repository becomes public, CodeQL and dependency review start running (they skip on a private repository without GitHub Code Security). Add a code scanning merge protection rule for CodeQL to `main.json` at that point.
