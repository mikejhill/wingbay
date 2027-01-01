"""Steps, routes, and the frozen plan."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from wingbay.packages import Action, InstallerScope, Package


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
    UPGRADE_DENIED = "the publisher does not let WinGet upgrade it; will be skipped"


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
    def title(self) -> str:
        """The package name, with the version when the step removes one of several."""
        if self.action is Action.UNINSTALL and self.target_version is not None:
            return f"{self.package.name} {self.target_version}"
        return self.package.name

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
