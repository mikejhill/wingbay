"""The action queue: changes queued across packages, the rules they meet, and their order.

A package holds at most one package action (install, upgrade, or uninstall)
and at most one pin change (pin or unpin). Contradictions are refused when
they are queued, and again when the queue becomes a plan, so the run order
of ADR-0016 (unpin, uninstall, install, upgrade, pin) can always hold.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Final

from wingbay.core.pins import Pin, PinKind, PinRules
from wingbay.core.planner import Request
from wingbay.exceptions import PinError, PlanError
from wingbay.models import RUN_ORDER, Action, Package, Step

# Why a step does not apply to a package; notes show them in parentheses.
NOT_INSTALLED: Final = "not installed"
UP_TO_DATE: Final = "up to date"
ALREADY_INSTALLED: Final = "already installed"
NO_SOURCE: Final = "no source to install from"
NOT_PINNED: Final = "not pinned"
PIN_REFUSES: Final = "{kind} pin; queue an unpin (P) first"
STALE_PIN: Final = "pinned but not installed; only an unpin (P) applies"
QUEUED_OTHER: Final = "already queued to {action}"
PIN_QUEUED: Final = "a pin is queued"
UNPIN_QUEUED: Final = "an unpin is queued"
UNINSTALL_QUEUED: Final = "queued to uninstall; a removed package keeps no pin"
PIN_WITH_UNINSTALL: Final = "a pin is queued; a removed package keeps no pin"


@dataclass(frozen=True, slots=True)
class PinRequest:
    """A pin to add: the package, its kind, and the range for a gating pin."""

    package: Package
    kind: PinKind
    version: str | None = None

    @property
    def detail(self) -> str:
        """The kind, with the range for a gating pin, such as ``Gating 1.2.*``."""
        return f"{self.kind.label} {self.version or ''}".strip()


@dataclass(frozen=True, slots=True)
class QueueEntry:
    """Everything queued for one package."""

    package: Package
    action: Action | None = None
    pin: PinRequest | None = None
    unpin: Pin | None = None

    @property
    def steps(self) -> tuple[Step, ...]:
        """The queued steps, in run order."""
        queued = {
            Step.UNPIN: self.unpin is not None,
            Step.PIN: self.pin is not None,
        }
        if self.action is not None:
            queued[Step.of(self.action)] = True
        return tuple(step for step in RUN_ORDER if queued.get(step, False))

    @property
    def is_empty(self) -> bool:
        """True when nothing is queued."""
        return not self.steps

    def without(self, step: Step) -> QueueEntry:
        """This entry with ``step`` dequeued."""
        if step is Step.PIN:
            return replace(self, pin=None)
        if step is Step.UNPIN:
            return replace(self, unpin=None)
        return replace(self, action=None) if step.action is self.action else self


class QueueRules:
    """Whether a step may join what a package already has queued."""

    @classmethod
    def reason(
        cls, step: Step, package: Package, pin: Pin | None, entry: QueueEntry | None = None
    ) -> str | None:
        """Why ``step`` cannot be queued for ``package``, or None when it can.

        ``pin`` is the pin WinGet keeps for the package, if any; ``entry`` is
        what the package already has queued.
        """
        queued = entry or QueueEntry(package)
        if step is Step.PIN:
            return cls._pin(package, queued)
        if step is Step.UNPIN:
            return cls._unpin(package, pin, queued)
        action = step.action
        if queued.action is not None and queued.action is not action:
            return QUEUED_OTHER.format(action=queued.action.value)
        if step is Step.UPGRADE:
            return cls._upgrade(package, pin, queued)
        if step is Step.UNINSTALL:
            return cls._uninstall(package, queued)
        return cls._install(package)

    @staticmethod
    def _uninstall(package: Package, queued: QueueEntry) -> str | None:
        if not package.is_installed:
            return STALE_PIN if package.pinned else NOT_INSTALLED
        return PIN_WITH_UNINSTALL if queued.pin is not None else None

    @staticmethod
    def _upgrade(package: Package, pin: Pin | None, queued: QueueEntry) -> str | None:
        """Blocking and Gating pins refuse an upgrade unless an unpin runs first."""
        if not package.is_installed:
            return STALE_PIN if package.pinned else NOT_INSTALLED
        if not package.is_upgradable:
            return UP_TO_DATE
        if pin is None or pin.kind is PinKind.PINNING or not package.pinned:
            return None
        return PIN_REFUSES.format(kind=pin.kind.label) if queued.unpin is None else None

    @staticmethod
    def _install(package: Package) -> str | None:
        if package.is_installed:
            return ALREADY_INSTALLED
        if package.pinned:
            return STALE_PIN
        return NO_SOURCE if package.source is None else None

    @staticmethod
    def _pin(package: Package, queued: QueueEntry) -> str | None:
        if queued.action is Action.UNINSTALL:
            return UNINSTALL_QUEUED
        if queued.unpin is not None:
            return UNPIN_QUEUED
        if not package.is_installed and package.pinned:
            return STALE_PIN
        if not package.is_installed and queued.action is not Action.INSTALL:
            return NOT_INSTALLED
        return None

    @staticmethod
    def _unpin(package: Package, pin: Pin | None, queued: QueueEntry) -> str | None:
        if pin is None and not package.pinned:
            return NOT_PINNED
        return PIN_QUEUED if queued.pin is not None else None


class ActionQueue:
    """Steps queued across packages, kept in the order packages joined."""

    def __init__(self) -> None:
        self._entries: dict[str, QueueEntry] = {}

    def __len__(self) -> int:
        """Number of queued steps."""
        return sum(len(entry.steps) for entry in self._entries.values())

    def __contains__(self, package_id: object) -> bool:
        """True when ``package_id`` has anything queued."""
        return package_id in self._entries

    def entries(self) -> list[QueueEntry]:
        """Every package with something queued."""
        return list(self._entries.values())

    def entry(self, package_id: str) -> QueueEntry | None:
        """What ``package_id`` has queued, if anything."""
        return self._entries.get(package_id)

    def steps(self, package_id: str) -> tuple[Step, ...]:
        """The steps ``package_id`` has queued, in run order."""
        entry = self._entries.get(package_id)
        return () if entry is None else entry.steps

    def has(self, package_id: str, step: Step) -> bool:
        """True when ``step`` is queued for ``package_id``."""
        return step in self.steps(package_id)

    def reason(self, step: Step, package: Package, pin: Pin | None) -> str | None:
        """Why ``step`` cannot join what ``package`` has queued, or None."""
        return QueueRules.reason(step, package, pin, self._entries.get(package.id))

    def add(
        self, step: Step, package: Package, pin: Pin | None, request: PinRequest | None = None
    ) -> str | None:
        """Queue ``step`` for ``package``; return why it was refused, or None.

        Raises:
            ValueError: If a pin step comes without a request, or an unpin
                without a pin to remove.
        """
        reason = self.reason(step, package, pin)
        if reason is not None:
            return reason
        entry = self._entries.get(package.id) or QueueEntry(package)
        if step is Step.PIN:
            if request is None:
                msg = "A pin step needs a pin request"
                raise ValueError(msg)
            entry = replace(entry, package=package, pin=request)
        elif step is Step.UNPIN:
            entry = replace(entry, package=package, unpin=pin or Pin(package.id, PinKind.PINNING))
        else:
            entry = replace(entry, package=package, action=step.action)
        self._entries[package.id] = entry
        return None

    def remove(
        self, package_id: str, step: Step | None = None, pin: Pin | None = None
    ) -> list[Step]:
        """Dequeue ``step`` (or everything) for ``package_id``; return every step removed.

        Removing an unpin also removes an upgrade that only its unpin allowed.
        """
        entry = self._entries.get(package_id)
        if entry is None:
            return []
        if step is None:
            del self._entries[package_id]
            return list(entry.steps)
        if step not in entry.steps:
            return []
        rest = entry.without(step)
        removed = [step]
        if step is Step.UNPIN and rest.action is Action.UPGRADE:
            alone = replace(rest, action=None)
            if QueueRules.reason(Step.UPGRADE, rest.package, pin, alone) is not None:
                rest = alone
                removed.append(Step.UPGRADE)
        self._store(rest)
        return removed

    def clear(self) -> None:
        """Dequeue everything."""
        self._entries.clear()

    def revalidate(
        self, lookup: Callable[[str], Package | None], pin_of: Callable[[Package], Pin | None]
    ) -> list[tuple[Package, Step]]:
        """Refresh queued packages and drop steps that no longer apply; return them.

        After a refresh a package may be gone, up to date, or pinned
        differently; each step is checked again in run order against the
        fresh package.
        """
        dropped: list[tuple[Package, Step]] = []
        for package_id, entry in list(self._entries.items()):
            fresh = lookup(package_id)
            if fresh is None:
                dropped.extend((entry.package, step) for step in entry.steps)
                del self._entries[package_id]
                continue
            pin = pin_of(fresh)
            kept = QueueEntry(fresh)
            for step in entry.steps:
                if QueueRules.reason(step, fresh, pin, kept) is not None:
                    dropped.append((fresh, step))
                    continue
                kept = self._with(kept, entry, step)
            self._store(kept)
        return dropped

    def requests(self) -> list[Request]:
        """The package actions, as planner requests in queue order."""
        return [
            Request(entry.package, entry.action)
            for entry in self._entries.values()
            if entry.action is not None
        ]

    def unpins(self) -> list[Pin]:
        """The pins to remove, in queue order."""
        return [entry.unpin for entry in self._entries.values() if entry.unpin is not None]

    def pins(self) -> list[PinRequest]:
        """The pins to add, in queue order."""
        return [entry.pin for entry in self._entries.values() if entry.pin is not None]

    def _store(self, entry: QueueEntry) -> None:
        if entry.is_empty:
            self._entries.pop(entry.package.id, None)
        else:
            self._entries[entry.package.id] = entry

    @staticmethod
    def _with(kept: QueueEntry, old: QueueEntry, step: Step) -> QueueEntry:
        """``kept`` with ``step`` copied from ``old``."""
        if step is Step.PIN and old.pin is not None:
            return replace(kept, pin=replace(old.pin, package=kept.package))
        if step is Step.UNPIN:
            return replace(kept, unpin=old.unpin)
        return replace(kept, action=step.action)


class QueueCheck:
    """Validate a whole queue before it becomes a plan."""

    @staticmethod
    def check(
        requests: Sequence[Request], unpins: Iterable[Pin], pins: Iterable[PinRequest]
    ) -> None:
        """Reject contradictions the run order cannot resolve.

        Raises:
            PlanError: If a package has two pin changes, or a pin and an uninstall,
                or a pin change is not safe to pass on.
        """
        changed: set[str] = set()
        uninstalled = {r.package.id.casefold() for r in requests if r.action is Action.UNINSTALL}
        try:
            for pin in unpins:
                PinRules.check_package(pin.package_id, pin.source)
                QueueCheck._once(changed, pin.package_id)
            for request in pins:
                PinRules.check(request.package, request.kind, request.version)
                QueueCheck._once(changed, request.package.id)
                if request.package.id.casefold() in uninstalled:
                    msg = f"Package {request.package.id} cannot be pinned and uninstalled"
                    raise PlanError(msg)
        except PinError as err:
            raise PlanError(str(err)) from err

    @staticmethod
    def _once(changed: set[str], package_id: str) -> None:
        key = package_id.casefold()
        if key in changed:
            msg = f"Package {package_id} has more than one pin change queued"
            raise PlanError(msg)
        changed.add(key)
