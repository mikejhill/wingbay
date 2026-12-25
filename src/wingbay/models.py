"""Domain value objects: packages, installer facts, routes, plans, and results."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

UNKNOWN_VERSION_MARKERS: Final = ("unknown", "<", ">")
MSSTORE_SOURCE: Final = "msstore"
# Escape sequences first, so their parameters go too; tab and newline survive.
CONTROL_CHARACTERS: Final = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"  # CSI sequences
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC sequences
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"  # other C0 and C1 controls
    r"|[\u200e\u200f\u202a-\u202e\u2066-\u2069]"  # bidi overrides that reorder text
)
WHITESPACE_RUNS: Final = re.compile(r"\s+")


class EnumParser:
    """Case-insensitive parsing of COM enum names into members."""

    @staticmethod
    def parse[E: StrEnum](enum_type: type[E], value: str | None, default: E) -> E:
        """Match ``value`` against member values, ignoring case."""
        if value is None:
            return default
        wanted = value.strip().lower()
        for member in enum_type:
            if member.value.lower() == wanted:
                return member
        return default


class Action(StrEnum):
    """What a plan item does to a package."""

    INSTALL = "install"
    UPGRADE = "upgrade"
    UNINSTALL = "uninstall"

    @property
    def label(self) -> str:
        """The action as a Title Case label, such as ``Upgrade``."""
        return self.value.capitalize()


class Step(StrEnum):
    """One kind of queued change: an action on a package, or a pin change."""

    UNPIN = "unpin"
    UNINSTALL = "uninstall"
    INSTALL = "install"
    UPGRADE = "upgrade"
    PIN = "pin"

    @property
    def label(self) -> str:
        """The step as a Title Case label, such as ``Unpin``."""
        return self.value.capitalize()

    @property
    def action(self) -> Action | None:
        """The package action this step runs, or None for a pin change."""
        return {
            Step.UNINSTALL: Action.UNINSTALL,
            Step.INSTALL: Action.INSTALL,
            Step.UPGRADE: Action.UPGRADE,
        }.get(self)

    @classmethod
    def of(cls, action: Action) -> Step:
        """The step that runs ``action``."""
        return cls(action.value)


# The order every run follows (ADR-0016): unpins first, so a queued upgrade is
# not refused by a Blocking or Gating pin; uninstalls before installs; installs
# before upgrades; pins last, so a pin applies to the version the run leaves.
RUN_ORDER: Final = (Step.UNPIN, Step.UNINSTALL, Step.INSTALL, Step.UPGRADE, Step.PIN)


class Route(StrEnum):
    """Which identity runs a plan item."""

    USER = "user"
    ADMIN = "admin"


class ElevationRequirement(StrEnum):
    """Installer elevation requirement, spelled as the WinGet COM API spells it."""

    UNKNOWN = "Unknown"
    ELEVATION_REQUIRED = "ElevationRequired"
    ELEVATION_PROHIBITED = "ElevationProhibited"
    ELEVATES_SELF = "ElevatesSelf"

    @classmethod
    def parse(cls, value: str | None) -> ElevationRequirement:
        """Return the member named by ``value``, or UNKNOWN for anything else."""
        return EnumParser.parse(cls, value, cls.UNKNOWN)


class InstallerScope(StrEnum):
    """Installer or installed scope, spelled as the WinGet COM API spells it."""

    UNKNOWN = "Unknown"
    USER = "User"
    SYSTEM = "System"

    @classmethod
    def parse(cls, value: str | None) -> InstallerScope:
        """Return the member named by ``value`` (``Machine`` means SYSTEM)."""
        if value is not None and value.strip().lower() == "machine":
            return cls.SYSTEM
        return EnumParser.parse(cls, value, cls.UNKNOWN)

    @property
    def cli_value(self) -> str | None:
        """Return the value WinGet's ``--scope`` option takes, if any."""
        return {InstallerScope.USER: "user", InstallerScope.SYSTEM: "machine"}.get(self)


class InstallerType(StrEnum):
    """Installer technology, spelled as the WinGet COM API spells it."""

    UNKNOWN = "Unknown"
    INNO = "Inno"
    WIX = "Wix"
    MSI = "Msi"
    NULLSOFT = "Nullsoft"
    ZIP = "Zip"
    MSIX = "Msix"
    EXE = "Exe"
    BURN = "Burn"
    MSSTORE = "MSStore"
    PORTABLE = "Portable"
    FONT = "Font"

    @classmethod
    def parse(cls, value: str | None) -> InstallerType:
        """Return the member named by ``value``, or UNKNOWN for anything else."""
        return EnumParser.parse(cls, value, cls.UNKNOWN)


@dataclass(frozen=True, slots=True)
class PackageDetails:
    """What a package is, from its catalog manifest; every field may be missing."""

    description: str | None = None
    publisher: str | None = None
    homepage: str | None = None
    license: str | None = None
    license_url: str | None = None

    @property
    def license_text(self) -> str | None:
        """The license name and its link, as far as the manifest gives them."""
        if self.license is not None and self.license_url is not None:
            return f"{self.license} ({self.license_url})"
        return self.license if self.license is not None else self.license_url

    @property
    def is_empty(self) -> bool:
        """Whether the catalog had nothing to say, as for local-only packages."""
        return all(
            value is None
            for value in (
                self.description,
                self.publisher,
                self.homepage,
                self.license,
                self.license_url,
            )
        )


@dataclass(frozen=True, slots=True)
class Package:
    """One package as the catalog reports it."""

    id: str
    name: str
    installed_version: str | None = None
    available_version: str | None = None
    source: str | None = None
    pinned: bool = False
    # The newest catalog version when WinGet hides the update, as it does for pins.
    newer_version: str | None = None

    def __post_init__(self) -> None:
        """Reject packages without an identity."""
        if not self.id.strip():
            msg = "Package id must not be empty"
            raise ValueError(msg)

    @property
    def is_installed(self) -> bool:
        """True when a version of the package is installed."""
        return self.installed_version is not None

    @property
    def is_upgradable(self) -> bool:
        """True when a newer version is available for an installed package."""
        return self.is_installed and self.available_version is not None

    @property
    def has_unknown_version(self) -> bool:
        """True when WinGet cannot tell which version is installed."""
        if self.installed_version is None:
            return False
        text = self.installed_version.strip().lower()
        return not text or text.startswith(UNKNOWN_VERSION_MARKERS)

    @property
    def is_local_only(self) -> bool:
        """True for entries that no configured source provides (ARP or MSIX only)."""
        return self.source is None


@dataclass(frozen=True, slots=True)
class InstallerFacts:
    """Elevation facts for one package, read from the WinGet COM API."""

    elevation: ElevationRequirement = ElevationRequirement.UNKNOWN
    scope: InstallerScope = InstallerScope.UNKNOWN
    installer_type: InstallerType = InstallerType.UNKNOWN
    nested_type: InstallerType = InstallerType.UNKNOWN
    installed_scope: InstallerScope = InstallerScope.UNKNOWN
    installed_type: InstallerType = InstallerType.UNKNOWN
    source: str | None = None
    # False when WinGet would find no installer for this PC (scope, architecture,
    # or installer type); the run would fail with 0x8A150010.
    has_installer: bool = True

    @property
    def effective_type(self) -> InstallerType:
        """The installer that actually runs: the nested one inside a zip."""
        if (
            self.installer_type is InstallerType.ZIP
            and self.nested_type is not InstallerType.UNKNOWN
        ):
            return self.nested_type
        return self.installer_type

    @property
    def is_msstore(self) -> bool:
        """True for packages from the Microsoft Store source."""
        return (self.source or "").lower() == MSSTORE_SOURCE


class RouteReason(StrEnum):
    """Why the router chose a route; shown on the Review screen."""

    ELEVATION_REQUIRED = "installer requires elevation"
    ELEVATES_SELF = "installer elevates itself"
    ELEVATION_PROHIBITED = "installer must not run elevated"
    MACHINE_SCOPE = "machine-scope installer"
    MSSTORE = "Microsoft Store package"
    USER_SCOPE = "user-scope package"
    MACHINE_INSTALL = "installed for all users"
    UNKNOWN_DEFAULT = "no elevation data; may prompt"
    UNKNOWN_ADMIN = "no elevation data; settings route it to admin"
    UNKNOWN_ASK = "no elevation data; choose a route"
    DEMOTED = "you chose user; may prompt"
    CHOSEN_ADMIN = "you chose admin"
    NO_INSTALLER = "no installer applies to this PC; will be skipped"


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """The route for one item, with the reason and what the user may change."""

    route: Route
    reason: RouteReason
    may_prompt: bool = False
    needs_choice: bool = False
    can_promote: bool = True
    blocked: bool = False

    @property
    def is_admin(self) -> bool:
        """True when the item needs administrator rights."""
        return self.route is Route.ADMIN

    @property
    def is_unknown(self) -> bool:
        """True when WinGet gave no elevation data, so either route may be right."""
        return self.reason in {
            RouteReason.UNKNOWN_DEFAULT,
            RouteReason.UNKNOWN_ADMIN,
            RouteReason.UNKNOWN_ASK,
        }


class Privilege(StrEnum):
    """Whether an action on a package needs administrator rights, for the lists."""

    ADMIN = "Admin"
    USER = "User"
    MAY_PROMPT = "May Prompt"
    UNKNOWN = "Unknown"

    @classmethod
    def of(cls, decision: RouteDecision) -> Privilege:
        """Summarize a route decision for a list column."""
        if decision.blocked:
            return cls.UNKNOWN
        if decision.needs_choice:
            return cls.MAY_PROMPT
        if decision.is_admin:
            return cls.ADMIN
        return cls.MAY_PROMPT if decision.may_prompt else cls.USER


@dataclass(frozen=True, slots=True)
class Dependency:
    """A package another package's installer needs first, as its manifest says."""

    id: str
    minimum: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """What ``winget show`` says about one package version (ADR-0022)."""

    id: str
    name: str
    version: str | None = None
    source: str | None = None
    dependencies: tuple[Dependency, ...] = ()
    # Dependencies Wingbay cannot plan as steps: Windows features, libraries,
    # and external ones, by kind.
    others: tuple[str, ...] = ()


class WinGetVersion:
    """Compare package versions roughly as WinGet does: dotted parts, numbers first."""

    PART: Final = re.compile(r"(\d+)(.*)")

    @classmethod
    def key(cls, version: str) -> tuple[tuple[int, str], ...]:
        """A sort key; trailing zero parts do not count."""
        parts: list[tuple[int, str]] = []
        for part in version.strip().lstrip("vV").split("."):
            match = cls.PART.fullmatch(part)
            parts.append((int(match[1]), match[2].lower()) if match else (-1, part.lower()))
        while parts and parts[-1] == (0, ""):
            parts.pop()
        return tuple(parts)

    @classmethod
    def at_least(cls, version: str, minimum: str) -> bool:
        """True when ``version`` is ``minimum`` or newer."""
        return cls.key(version) >= cls.key(minimum)


@dataclass(frozen=True, slots=True)
class PlanItem:
    """One frozen step of a run."""

    seq: int
    action: Action
    package: Package
    decision: RouteDecision
    target_version: str | None = None
    scope: InstallerScope = InstallerScope.UNKNOWN
    # Steps that install this item's missing dependencies; it runs only if they
    # all succeed (ADR-0022).
    needs: tuple[int, ...] = ()
    # Why this step is in the plan, or what about its dependencies Review shows.
    note: str | None = None
    # Run as the user with --skip-dependencies: earlier steps installed them.
    skip_dependencies: bool = False

    def __post_init__(self) -> None:
        """Reject sequence numbers below one."""
        if self.seq < 1:
            msg = f"Plan item seq must be >= 1, got {self.seq}"
            raise ValueError(msg)

    @property
    def route(self) -> Route:
        """The route this item runs on."""
        return self.decision.route

    @property
    def why(self) -> str:
        """The route's reason, with what the item's dependencies add."""
        reason = str(self.decision.reason)
        return f"{reason}; {self.note}" if self.note is not None else reason


@dataclass(frozen=True, slots=True)
class Plan:
    """An ordered, frozen list of plan items."""

    items: tuple[PlanItem, ...] = ()

    def __post_init__(self) -> None:
        """Require unique, increasing sequence numbers."""
        seqs = [item.seq for item in self.items]
        if seqs != sorted(set(seqs)):
            msg = f"Plan sequence numbers must be unique and increasing: {seqs}"
            raise ValueError(msg)

    def __len__(self) -> int:
        """Number of items in the plan."""
        return len(self.items)

    @property
    def is_empty(self) -> bool:
        """True when nothing would run."""
        return not self.items

    @property
    def admin_items(self) -> tuple[PlanItem, ...]:
        """Items that need administrator rights."""
        return tuple(item for item in self.items if item.decision.is_admin)

    @property
    def uninstall_items(self) -> tuple[PlanItem, ...]:
        """Items that remove a package."""
        return tuple(item for item in self.items if item.action is Action.UNINSTALL)

    @property
    def has_uninstall(self) -> bool:
        """True when the plan removes at least one package."""
        return bool(self.uninstall_items)

    @property
    def blocked_items(self) -> tuple[PlanItem, ...]:
        """Items that cannot run on this PC and will be skipped."""
        return tuple(item for item in self.items if item.decision.blocked)

    @property
    def needs_choice(self) -> tuple[PlanItem, ...]:
        """Items whose route the user must choose before the run starts."""
        return tuple(item for item in self.items if item.decision.needs_choice)

    def expected_prompts(self, *, brokered: int = 0) -> int:
        """Return the UAC prompts the run should cause.

        ``brokered`` admin items share one broker prompt; every other admin
        item prompts on its own.
        """
        admin = len(self.admin_items)
        shared = min(brokered, admin)
        return admin - shared + (1 if shared else 0)

    def by_action(self) -> dict[Action, tuple[PlanItem, ...]]:
        """Group items by action, keeping plan order inside each group."""
        groups: dict[Action, list[PlanItem]] = {}
        for item in self.items:
            groups.setdefault(item.action, []).append(item)
        return {action: tuple(items) for action, items in groups.items()}


class ItemStatus(StrEnum):
    """Lifecycle state of one plan item during a run."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "done"
    FAILED = "failed"
    SKIPPED = "skipped"

    @property
    def is_final(self) -> bool:
        """True once the item will not change again."""
        return self in {ItemStatus.SUCCEEDED, ItemStatus.FAILED, ItemStatus.SKIPPED}


@dataclass(frozen=True, slots=True)
class ItemResult:
    """The outcome of one plan item."""

    seq: int
    status: ItemStatus
    exit_code: int | None = None
    message: str = ""
    reboot_required: bool = False
    # What WinGet or the installer printed, already sanitized; may be empty.
    output: str = ""
    # WinGet's diagnostic log for this item's winget run, when it was found.
    winget_log: str | None = None
    # The installer's own log, for installers that take a log path.
    installer_log: str | None = None

    def __post_init__(self) -> None:
        """Only final states are results."""
        if not self.status.is_final:
            msg = f"An item result needs a final status, got {self.status}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class PinStepResult:
    """How one pin or unpin went, or that it is running.

    Pin changes run outside the plan: unpins before its first item and pins
    after its last, through WinGet's pin store and never the broker.
    """

    step: Step
    package: Package
    status: ItemStatus
    message: str = ""
    # What the pin is: its kind, and its range for a gating pin.
    detail: str = ""
    # The plain ``winget pin`` command for this change.
    command: str = ""


@dataclass(slots=True)
class RunSummary:
    """Accumulated results of one run."""

    plan: Plan
    results: dict[int, ItemResult] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    cancelled: bool = False
    # Where this run's logs are, when it kept any.
    log_dir: str | None = None
    item_logs: dict[int, str] = field(default_factory=dict)
    # Every line the Run screen showed, timestamped, for the Summary screen.
    transcript: list[str] = field(default_factory=list)
    # Unpins that ran before the plan and pins that ran after it, in run order.
    pin_results: list[PinStepResult] = field(default_factory=list[PinStepResult])
    # Plan items that ran through the broker.
    brokered: set[int] = field(default_factory=set[int])

    def record(self, result: ItemResult) -> None:
        """Store the result for an item of the plan."""
        if result.seq not in {item.seq for item in self.plan.items}:
            msg = f"Result for unknown seq {result.seq}"
            raise ValueError(msg)
        self.results[result.seq] = result

    def count(self, status: ItemStatus) -> int:
        """Number of results with ``status``, pin changes included."""
        items = sum(1 for result in self.results.values() if result.status is status)
        return items + sum(1 for result in self.pin_results if result.status is status)

    @property
    def failed(self) -> tuple[PlanItem, ...]:
        """Plan items that failed, in plan order."""
        return tuple(
            item
            for item in self.plan.items
            if (result := self.results.get(item.seq)) is not None
            and result.status is ItemStatus.FAILED
        )

    @property
    def reboot_required(self) -> bool:
        """True when any item asked for a reboot."""
        return any(result.reboot_required for result in self.results.values())

    @property
    def all_succeeded(self) -> bool:
        """True when every item of the plan and every pin change succeeded."""
        items = len(self.results) == len(self.plan) and all(
            result.status is ItemStatus.SUCCEEDED for result in self.results.values()
        )
        return items and all(r.status is ItemStatus.SUCCEEDED for r in self.pin_results)


class DisplayText:
    """Sanitize text from installers and catalogs before it reaches a terminal."""

    @staticmethod
    def clean(text: str, *, limit: int = 2000) -> str:
        """Strip control characters and escape sequences, then cap the length."""
        cleaned = CONTROL_CHARACTERS.sub("", text)
        return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"

    @classmethod
    def cell(cls, text: str | None, *, limit: int = 200) -> str:
        """Clean ``text`` for one table cell: one line, runs of whitespace collapsed."""
        if text is None:
            return ""
        return cls.clean(WHITESPACE_RUNS.sub(" ", text).strip(), limit=limit)


class ExitCodes:
    """WinGet and installer exit codes the app treats specially."""

    # The change applied but takes effect after a restart.
    REBOOT_SUCCESS: Final = frozenset({0x8A150109, 0x8A15010B, 3010, 1641})
    REBOOT_FAILED: Final = 0x8A15010A
    # Installer exit codes are small; larger values read better as HRESULTs.
    HEX_ABOVE: Final = 0xFFFF
    # Unsigned values from here up are small negative exit codes, not HRESULTs.
    SMALL_NEGATIVE: Final = 0xFFFF0000
    NAMES: Final = {
        0x8A150010: "no applicable installer",
        0x8A150011: "installer hash mismatch",
        0x8A150052: "portable package change failed",
        0x8A150114: "the manifest does not allow upgrades through WinGet",
        0x8A150014: "package not found",
        0x8A15002B: "no applicable upgrade",
        0x8A15003A: "blocked by policy",
        0x8A150061: "already installed",
        0x8A150101: "package in use",
        0x8A150109: "restart required to finish",
        0x8A15010A: "failed; restart required",
        0x8A15010B: "restart required to finish",
        0x8A15010C: "cancelled by the user",
        0x8A15010F: "installer blocked by policy",
        0x8A150030: "uninstall failed",
        1602: "cancelled by the user",
        1618: "another installation is in progress",
        1730: "needs administrator rights",
        1641: "restart started",
        3010: "restart required to finish",
    }
    # Plain-English meaning and what to try, for the codes users meet most.
    EXPLANATIONS: Final = {
        0x8A150010: "WinGet found no installer in the manifest that fits this PC: the scope "
        "(user or machine), architecture, installer type, or locale does not match.",
        0x8A150011: "The download differs from what the WinGet manifest expects, so "
        "nothing was installed. Usually the publisher has replaced the file and the "
        "manifest has not caught up yet; try again in a few days.",
        0x8A150014: "No package with this id exists in the source.",
        0x8A150052: "WinGet could not replace the portable package's files, often because "
        "a program from its folder was running. The old version may be incomplete.",
        0x8A150114: "The publisher's manifest does not allow WinGet to upgrade this "
        "package; nothing changed. Upgrade it with the publisher's own updater, or pin "
        "it (p) so selecting all upgrades skips it.",
        0x8A15002B: "WinGet found no newer version that can upgrade the installed one.",
        0x8A15003A: "A group policy blocks this operation.",
        0x8A150061: "The package is already installed.",
        0x8A150101: "The application is running; close it and try again.",
        0x8A150109: "The change succeeded and finishes after a restart.",
        0x8A15010A: "The installer failed and Windows needs a restart before it can retry.",
        0x8A15010B: "The change succeeded and finishes after a restart.",
        0x8A15010C: "The installer was cancelled.",
        0x8A15010F: "A policy blocks this installer.",
        1602: "The installer was cancelled.",
        1603: "The installer hit a fatal error; WinGet's log has the installer's own messages.",
        1618: "Another installation was running, so this one did not start; nothing changed.",
        1730: "Removing it needs administrator rights.",
        1641: "The installer started a restart.",
        3010: "The change succeeded and finishes after a restart.",
    }

    @staticmethod
    def unsigned(code: int) -> int:
        """Return ``code`` as an unsigned 32-bit value (HRESULTs arrive signed)."""
        return code & 0xFFFFFFFF

    @classmethod
    def needs_reboot(cls, code: int) -> bool:
        """True when ``code`` reports success pending a restart."""
        return cls.unsigned(code) in cls.REBOOT_SUCCESS

    @classmethod
    def is_success(cls, code: int) -> bool:
        """True for zero and the success-with-restart codes."""
        return code == 0 or cls.needs_reboot(code)

    @classmethod
    def explain(cls, code: int) -> str | None:
        """Return what ``code`` means in plain English, when known."""
        return cls.EXPLANATIONS.get(cls.unsigned(code))

    @classmethod
    def describe(cls, code: int) -> str:
        """Return a short description such as ``0x8A15002B (no applicable upgrade)``."""
        value = cls.unsigned(code)
        text = f"0x{value:08X}" if value > cls.HEX_ABOVE else str(value)
        if value >= cls.SMALL_NEGATIVE:
            # A small negative exit code, such as -5, read as unsigned (0xFFFFFFFB).
            text = f"{value - 2**32} (0x{value:08X})"
        name = cls.NAMES.get(value)
        return text if name is None else f"{text} ({name})"
