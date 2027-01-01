---
type: reference
status: active
authority: informative
criticality: high
review:
  status: needs-review
---

# Security and the Elevated Broker

The broker is optional. Without it, Wingbay runs entirely as the user, and each installer that needs administrator rights shows its own UAC prompt. With it, a run that has administrator items costs one UAC prompt, and an elevated PowerShell process runs those items for that run only.

> [!NOTE]
> This threat model describes the design as implemented in `src/wingbay/broker/` and `src/wingbay/resources/broker.ps1`. It has not had an independent security review. One check (parent process verification under real UAC, spike S3) has passed in one real run and still needs a full manual test before 1.0; see [Residual Risks](#residual-risks).

## Notice

Before you run `wingbay broker install`, know what it adds:

- **What it installs:** one script, `%ProgramFiles%\Wingbay\broker.ps1`. Only administrators and SYSTEM can change that folder; users can read it.
- **When it runs:** only during a Wingbay run that has administrator items, after you confirmed the plan on Review (or with `--yes` in the CLI). Windows shows one UAC prompt per run.
- **What it can do:** run Microsoft's signed `winget.exe` with `install`, `upgrade`, or `uninstall`, `--exact --id <id>`, for the items of the confirmed plan, from allowlisted sources only. Each item runs at most once.
- **What it cannot do:** accept free-form arguments or installer overrides, run any other program, accept a plan from a process other than the Wingbay process that started it, or keep running after the run.
- **What it records:** each command and its exit code, or that it was stopped, appended to `%ProgramData%\Wingbay\audit.log`.
- **How to remove it:** `wingbay broker uninstall` deletes `%ProgramFiles%\Wingbay\` (one UAC prompt). The audit log is kept.

## Assets and Trust Boundaries

| Asset | Why it matters |
| --- | --- |
| Administrator rights during a run | The broker holds them; misuse means arbitrary code as administrator. |
| The confirmed plan | The only work the user approved. |
| The broker script | If it can be changed, the elevated code can be changed. |
| The pipe | The only channel into the elevated process. |

| Boundary | Inside | Outside |
| --- | --- | --- |
| Elevated | The broker, `winget.exe` it starts, `%ProgramFiles%\Wingbay\`, `%ProgramData%\Wingbay\` | Everything the user can write |
| User | The Wingbay app, the bridge, user-writable `site-packages`, the user's WinGet settings | Other users, other sessions, remote machines |

## Attackers Considered

- **Another unelevated process in the same session** that tries to connect to the pipe, impersonate the app, or feed the broker a plan.
- **A process of another user, another session, or a remote machine** that tries to reach the pipe.
- **A malicious package id, version, source name, or catalog text** that tries to inject arguments or terminal escape sequences.
- **A tampered or outdated broker script.**
- **A hostile WinGet configuration** that weakens WinGet's own checks for the elevated run.

Out of scope: an attacker who already has administrator rights, and an attacker who controls the user's own account and can therefore drive the app itself (see [Residual Risks](#residual-risks)).

## Controls

### Installation

1. `wingbay broker install` runs the packaged `install-broker.ps1` in an elevated Windows PowerShell (one UAC prompt) with a command line the prompt's details show in plain words: `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "<package>\resources\install-broker.ps1" -Action Install -Source "<package>\resources\broker.ps1" -Sha256 <pinned hash>`. No encoded command is used. The script takes the target folder from the system, never from an argument, and creates `%ProgramFiles%\Wingbay\` with a protected ACL: administrators and SYSTEM full control, users read and execute. If an earlier version created that folder or `%ProgramData%\Wingbay\` with other capitals, it corrects the name and keeps the contents ([ADR-0026](decisions/0026-spell-the-broker-folders-wingbay.md)). `wingbay broker uninstall` runs the same script with `-Action Uninstall`.
   The setup script runs from the installed package, and the same user can change it; the same user can also change the rest of Wingbay, and Wingbay starts it. Approving the prompt trusts the Wingbay installation as much as running any program elevated does. The pinned hash protects the installed broker after that, not the install step.
2. It copies the packaged `broker.ps1` to a staging file, hashes it, and refuses to install unless the hash equals the pinned `broker.sha256` shipped in the wheel.
3. The app reports the broker as `ready` only when the installed file's SHA-256 matches the pinned hash; otherwise `hash mismatch`, and no broker starts.

### Launch

1. The app resolves `%ProgramFiles%`, `%ProgramData%`, and the in-box `powershell.exe` through the Windows known-folder API, not environment variables.
2. It creates a pipe named `wingbay-` plus 32 random hex digits, with `FILE_FLAG_FIRST_PIPE_INSTANCE` (fails if the name already exists), `PIPE_REJECT_REMOTE_CLIENTS`, and a protected DACL that grants access only to the current user and SYSTEM.
3. It starts `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%ProgramFiles%\Wingbay\broker.ps1" -Pipe <name> -ParentPid <app pid>` through `ShellExecuteEx` with the `runas` verb.
4. When a client connects, the app requires that the client process id equals the process id it launched.
5. The broker's first message carries its own SHA-256; the app requires it to equal the pinned hash and the protocol version to match.

### Broker Self-Checks

Before it reads a plan, the broker:

1. Sets `$PSModuleAutoloadingPreference = 'None'` as its first statement, so no module loads from `PSModulePath`. It uses only .NET Framework and Windows Runtime types and reads no profile.
2. Refuses to run unless its own path is `%ProgramFiles%\Wingbay\broker.ps1`.
3. Connects to the pipe with the `Identification` impersonation level, so the pipe server can learn who the broker is but never act as it.
4. Requires that its real parent process (read from WMI), the claimed parent id, and the pipe server process id are the same process; that the pipe server is in the broker's session; that the parent started before the broker; and that the parent's owner SID is the broker's own user SID. It holds the parent's process handle so the id cannot be reused.

### Plan Checks

When the plan arrives, the broker:

1. Resolves `winget.exe` from the installed App Installer package (`Microsoft.DesktopAppInstaller_8wekyb3d8bbwe`) under `%ProgramFiles%\WindowsApps`, requires a Store or System package signature, and requires that `winget.exe` has a valid Authenticode signature (checked by Windows, so a timestamped signature stays valid after its certificate expires) from a `CN=Microsoft Corporation` certificate. It never uses `PATH`.
2. Does not check WinGet's admin settings or App Installer policies. Three of them allow flags that skip a check, and the broker never passes those flags; [WinGet Settings That Skip a Check](#winget-settings-that-skip-a-check) explains why it runs with them on.
3. Intersects the sources from `winget source export` with its allowlist: `%ProgramFiles%\Wingbay\allowlist.json` (administrators only) when present, otherwise `winget`. The app applies the `broker.sources` setting before it sends the plan; the broker's allowlist is the final word.
4. Validates every field with strict `\A...\z` patterns: ids and versions start with a letter or digit and contain only letters, digits, `.`, `+`, `_`, and `-`; ops are `install`, `upgrade`, or `uninstall`; scopes are `machine` or `user`; unknown or missing keys, repeated seqs, more than 500 items, and lines over 65,536 characters are refused. The app applies the same rules in `wingbay.broker.core.protocol`, and both sides share contract vectors.
5. Freezes the plan and replies with the accepted seqs.

### WinGet Settings That Skip a Check

These admin settings, and the App Installer group policies that force them, do not change how WinGet installs a package by id. Each one only allows a flag that skips a check:

| Setting (policy) | What it allows | Can the broker use it? |
| --- | --- | --- |
| `LocalManifestFiles` (`EnableLocalManifestFiles`) | `--manifest`: install from a manifest file on the PC instead of a source | No. The broker never builds the flag and refuses it. |
| `InstallerHashOverride` (`EnableHashOverride`) | `--ignore-security-hash`: run an installer that does not match its manifest | No. The broker never builds the flag and refuses it. |
| `LocalArchiveMalwareScanOverride` (`EnableLocalArchiveMalwareScanOverride`) | `--ignore-local-archive-malware-scan`: skip the malware scan of an archive from a local manifest | No. The broker never builds the flag and refuses it. |

Up to version 0.8.0 the broker refused to run while any of them was on. Since [ADR-0018](decisions/0018-run-the-broker-with-winget-settings-that-skip-a-check.md) it runs with them, because its own argument checks already keep every one of those flags out, and a contract test keeps that true: each flag in the table must be in the broker's `ForbiddenFlags`. The refusal guarded only against a mistake in those checks, and it cost the single UAC prompt on any PC where someone tests their own manifests.

The user still hears about each setting once. Before a run, Wingbay reads them unelevated (`WingetSettingsProbe` in `src/wingbay/risks/winget_settings.py`) and, for each one that is on and not yet accepted, explains what it allows and how to turn it off. Review shows a dialog whose default answer is Go Back; the CLI prints the warning, and a typed yes at its prompt accepts it (`--yes` warns but accepts nothing). The accepted names go to `acknowledged.json` in the settings folder (`~/.config/wingbay/` or `$XDG_CONFIG_HOME/wingbay/`), so a setting turned on later is explained again. `wingbay doctor` lists the settings that are on with a warning, never a failure.

That file only decides whether Wingbay warns again. The broker never reads it, nothing elevated trusts it, and anything running as the user can edit it; an edit changes nothing the broker does.

### Running Items

1. Each `run` request must name a frozen seq that has not run; anything else ends the session.
2. The broker builds the argument list itself: `install | upgrade | uninstall --exact --id <id> [--version <v>] --source <source> [--scope <scope>] --silent --disable-interactivity`, plus the agreement flags for install and upgrade. It asserts that no forbidden flag (`--override`, `--custom`, `--location`, `--manifest`, `--ignore-security-hash`, `--ignore-local-archive-malware-scan`, `--force`, `--dependency-source`, and their short forms) is present.
3. While `winget.exe` runs, it relays the bytes winget prints as `output` messages (base64, at most 4,096 bytes each) and sends a `progress` note every half second while winget is silent. The app decodes them as text to show and parses nothing in them; they cannot start, change, or repeat an item. The broker never passes `--log`, so an elevated process never writes to a path the user chose.
4. It appends a record (time, user, plan hash, arguments, and result) to `%ProgramData%\Wingbay\audit.log`. The folder ACL lets only administrators and SYSTEM write.
5. If the pipe closes while `winget.exe` runs (the user interrupted the run, or the app is gone), it ends that `winget.exe` and records `stopped`. It never ends an installer WinGet started ([ADR-0036](decisions/0036-end-the-brokers-winget-when-the-pipe-closes.md)).
6. It exits when every frozen item has run, when the pipe closes, when the parent exits, or when no plan arrives within 120 seconds. Once the plan is accepted it waits for each run request without a limit, so user-route steps of any length can run in between; an app that hangs without exiting keeps it waiting, holding only the approved plan ([ADR-0021](decisions/0021-keep-the-broker-for-the-whole-run.md)).

### Display Safety

Text from catalogs, installers, the bridge, and the broker passes through `DisplayText.clean` before the TUI or CLI shows it (UX-11). It strips terminal control characters and escape sequences and caps the length.

## Residual Risks

| Risk | Status and mitigation |
| --- | --- |
| The elevated `winget.exe` reads the user's WinGet `settings.json`; the user (or malware running as the user) can edit it. | Settings there change WinGet behavior only within its normal, signed code paths. The admin settings that allow skipping a check need an administrator to turn on, and the flags they allow are ones the broker never passes. |
| A setting that skips a check is on, so other programs running as the user can install from an unreviewed manifest or skip a hash or malware check. | Wingbay cannot prevent this and does not make it worse; it explains each such setting once before a run and how to turn it off, and `wingbay doctor` keeps listing it. An installer that needs administrator rights still shows its own UAC prompt. |
| Over-the-shoulder elevation: a standard user approves the UAC prompt with a different administrator account. | The broker then runs as that administrator; its owner SID differs from the pipe server's and the pipe DACL does not grant it access, so the broker refuses. Wingbay says so before any step runs and asks whether to go back or continue with per-item prompts. |
| Parent process verification of an elevated process under real UAC (spike S3). | `ShellExecuteEx` with `runas` may give the broker a parent other than the app process; the broker would then refuse every run. The Windows pipe tests cover the check with a non-elevated harness only. One real run under UAC has passed this check (the broker went on to refuse a WinGet setting, as versions up to 0.8.0 did). The `e2e` CI job runs the installed broker on a runner that elevates without a prompt. A full manual check under real UAC is required before 1.0. |
| The bridge runs unelevated from user-writable `site-packages`. | It is inside the user's own trust boundary: anything that can change it can already act as the user. It never runs elevated, and the broker does not trust it. |
| Package installers run as administrator. | WinGet's own controls (manifest hash, signature checks, and the sources you configured) apply; Wingbay does not add trust in packages. Review shows every item before it runs. |

Report a vulnerability through the process in [SECURITY.md](../SECURITY.md).
