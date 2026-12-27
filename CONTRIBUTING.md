# Contributing to Wingbay

Changes reach `main` only through pull requests. Every pull request passes `uv run poe check` and the CI checks before it merges.

## Development Setup

Prerequisites: Windows 10 or 11 for the full suite, Python 3.12 or later, [uv](https://docs.astral.sh/uv/), and Git. The core, protocol, and TUI tests also run on Linux and macOS.

1. Clone the repository and enter it:

   ```powershell
   git clone https://github.com/mikejhill/wingbay
   cd wingbay
   ```

2. Install the locked dependencies, including the dev group:

   ```powershell
   uv sync
   ```

3. Run every quality gate:

   ```powershell
   uv run poe check
   ```

   `check` runs `format-check`, `lint` (Ruff), `typecheck` (ty, strict), `imports` (import-linter layer contracts), and `test` (pytest with a 90% coverage floor). All five must pass.

4. Try the app without touching real packages:

   ```powershell
   uv run wingbay --demo
   ```

## Tasks

Run any task with `uv run poe <task>`. `uv run poe --help` lists them all.

| Task | Use it to |
| --- | --- |
| `check` | Run every quality gate. Run it before you push. |
| `fix` | Format and apply safe lint fixes. |
| `snap` | Regenerate TUI snapshots after an intended visual change. Review the new SVGs in the diff. |
| `bench` | Run the performance budgets, without coverage tracing. |
| `e2e` | Run every end-to-end test against the real WinGet and uv. |
| `e2e-packages` | Install, upgrade, pin, and uninstall harmless real packages ([how](docs/testing.md#real-packages-on-your-pc)). |
| `integration` | Run read-only tests against the real WinGet on this machine. |
| `pester` | Run the Pester tests for `bridge.ps1` and `broker.ps1` (Windows). |
| `psscriptanalyzer` | Lint the PowerShell resources (Windows, needs PowerShell 7 for the analyzer host). |
| `broker-hash` | Rewrite `src/wingbay/resources/broker.sha256` after editing `broker.ps1`. |
| `brand` | Regenerate brand rasters from `docs/brand/icon.svg`. |
| `mutate` | Run mutation testing on `core/` and `elevation/protocol.py`. Linux or WSL only: run `uv run --group mutation poe mutate`. |
| `lint-workflows` | Lint GitHub Actions workflows with actionlint and zizmor. |

See [docs/testing.md](docs/testing.md) for what each test layer covers.

## Rules

- **Never touch real packages in tests.** Only `tests/e2e/` may, only when asked with `WINGBAY_E2E_INSTALL=1`, and only packages that were not installed before ([ADR-0028](docs/decisions/0028-test-real-packages-on-a-pc-in-use.md)). Unit and UX tests use `wingbay.backend.fake`. Integration tests are read-only. The Windows pipe tests run the broker in dry-run mode through `tests/harness/broker-harness.ps1`.
- **Editing `broker.ps1` requires a new hash.** The app pins the broker's SHA-256 in `src/wingbay/resources/broker.sha256` and refuses a broker that does not match. After any change to `src/wingbay/resources/broker.ps1`, run `uv run poe broker-hash` and commit both files together. `tests/windows/test_broker_pipe.py` fails when they disagree.
- **Keep the layers.** `uv run poe imports` enforces the dependency rules in [docs/architecture.md](docs/architecture.md). Fix the design rather than the contract.
- **Keep the UX contract.** A change to user-facing behavior updates [docs/design/ux-contract.md](docs/design/ux-contract.md) and its test in the same pull request.
- **Record decisions.** A change that reverses or extends a decision in [docs/decisions/](docs/decisions/README.md) adds a new ADR.
- **Use synthetic examples.** Fixtures, docs, and screenshots use fictitious names such as Contoso and Fabrikam, never real people, machines, or user paths.

## Commits and Pull Requests

- Commit messages and pull request titles follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/): `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`, `style:`. Release Please builds the changelog and the next version from them; see [docs/releasing.md](docs/releasing.md).
- `main` accepts changes only through pull requests, merged with squash merge, so the pull request title becomes the commit on `main`.
- Required checks (`CI passed`, `PR title`, and `mutation-floor`) must pass before merge. Do not bypass the [rulesets](.github/rulesets/README.md).
- Report security issues privately; see [SECURITY.md](SECURITY.md).
