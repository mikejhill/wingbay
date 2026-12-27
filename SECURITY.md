# Security Policy

Report vulnerabilities privately through GitHub. Do not open a public issue, discussion, or pull request for a suspected vulnerability.

## Reporting a Vulnerability

1. Open the repository's [Security tab](https://github.com/mikejhill/wingbay/security).
2. Select **Report a vulnerability**. This opens a private security advisory that only the maintainers can see.
3. Describe the issue, the affected version, the steps to reproduce it, and the impact you expect.

The project is maintained on a best-effort basis, with no guaranteed response time. The fix, the advisory, and the credit you want are coordinated in the private advisory before anything is published.

## Supported Versions

Wingbay is in alpha. Only the latest release receives security fixes.

| Version | Supported |
| --- | --- |
| Latest release | Yes |
| Older releases | No |

## Scope

In scope:

- **The elevated broker** (`src/wingbay/resources/broker.ps1`, installed to `%ProgramFiles%\Wingbay\`): anything that makes it run a command other than the frozen `winget install | upgrade | uninstall --exact --id` items, run an item twice, accept a plan from a process other than its Wingbay parent, use a source outside the allowlist, or keep running after its run.
- **The per-run named pipe** between the app and the broker: connection by another process, user, session, or remote client; message parsing; plan validation in `src/wingbay/broker/core/protocol.py`.
- **Broker installation and launch** (`src/wingbay/broker/`): hash pinning, the install location and its ACL, and how `powershell.exe` and `winget.exe` are resolved.
- **The bridge** (`src/wingbay/resources/bridge.ps1` and `src/wingbay/packages/adapters/bridge.py`): injection through package ids, names, versions, or catalog text, and terminal escape sequences that reach the display.

Out of scope:

- Vulnerabilities in WinGet, App Installer, the Microsoft.WinGet.Client module, package manifests, or the installers that packages run. Report those to their owners.
- Attacks that need administrator rights, or control of the user's own account, on the same machine. The bridge runs unelevated inside the user's own trust boundary.
- The residual risks already documented in [docs/security.md](docs/security.md), unless you show a way past their stated mitigations.

The threat model and the broker's checks are in [docs/security.md](docs/security.md).
