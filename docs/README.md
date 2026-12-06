---
type: overview
status: active
authority: informative
criticality: low
review:
  status: unreviewed
---

# WinGBay Documentation

This folder holds everything deeper than the [root README](../README.md): why WinGBay works the way it does, how it is built, how the elevated broker is secured, and how it is tested and released.

Start with the [design philosophy](design/philosophy.md). Every other decision traces to one of its principles. Read [security.md](security.md) before you install the broker or change anything under `src/wingbay/elevation/` or `src/wingbay/resources/`.

## Contents

| Document | Purpose |
| --- | --- |
| [design/](design/README.md) | Philosophy (principles P1 to P6) and the UX contract (promises UX-01 to UX-15 and their tests). |
| [architecture.md](architecture.md) | Layers, import contracts, the bridge and broker child processes, and the main flow. |
| [security.md](security.md) | Threat model, the broker's checks, and residual risks. |
| [testing.md](testing.md) | Test layers, commands, the coverage floor, and the rule that tests never touch real packages. |
| [releasing.md](releasing.md) | Release Please flow, version rules, and release assets. |
| [decisions/](decisions/README.md) | Architecture decision records (ADRs). |
| [brand/](brand/README.md) | Name, icon, wordmark, and the README header. |
