## Summary

<!-- What changes and why. The PR title becomes the squash commit: use
Conventional Commits, for example `feat: add bulk uninstall`. -->

## Verification

- [ ] `uv run poe check` passes
- [ ] `uv run poe pester` passes (when PowerShell resources change)
- [ ] `uv run poe integration` passes locally (when WinGet interaction changes)
- [ ] UX contract tests or snapshots updated (when user-facing behavior changes)
