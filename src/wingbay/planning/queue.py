"""The action queue: changes queued across packages, the rules they meet, and their order.

A package holds at most one package action (install, upgrade, or uninstall)
and at most one pin change (pin or unpin). The newest step wins: queueing one
replaces whatever it contradicts, so the run order of ADR-0016 (unpin,
uninstall, install, upgrade, pin) can always hold. A queue that becomes a plan
is checked again.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Final

from wingbay.packages import Action, Package
from wingbay.pins import Pin, PinError, PinKind, PinRules
from wingbay.planning.errors import PlanError
from wingbay.planning.models import RUN_ORDER, Step
from wingbay.planning.planner import Request

# Why a step does not apply to a package; notes show them in parentheses.
NOT_INSTALLED: Final = "not installed"
UP_TO_DATE: Final = "up to date"
ALREADY_INSTALLED: Final = "already installed"
NO_SOURCE: Final = "no source to install from"
NOT_PINNED: Final = "not pinned"
PIN_REFUSES: Final = "{kind} pin; queue an unpin (p) first"
STALE_PIN: Final = "pinned but not installed; only an unpin (p) applies"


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

    def replacing(self, step: Step) -> QueueEntry:
        """This entry without the steps that queueing ``step`` replaces.

        A package action replaces the package action, and a pin change the pin
        change. A removed package keeps no pin, so an uninstall also replaces a
        pin, and a pin an uninstall.
        """
        if step is Step.UNPIN:
            return replace(self, pin=None)
        if step is Step.PIN:
            action = None if self.action is Action.UNINSTALL else self.action
            return replace(self, action=action, unpin=None)
        return replace(self, action=None, pin=None if step is Step.UNINSTALL else self.pin)


class QueueRules:
    """Whether a step fits a package, given its state and what it has queued."""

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
            return NOT_PINNED if pin is None and not package.pinned else None
        if step is Step.UPGRADE:
            return cls._upgrade(package, pin, queued)
        if step is Step.UNINSTALL:
            return cls._uninstall(package)
        return cls._install(package)

    @staticmethod
    def overrides_pin(step: Step, package: Package, entry: QueueEntry | None = None) -> bool:
        """Whether ``step`` changes a package the user pinned, which needs confirmation.

        A queued unpin already says the pin should go, and pin changes manage
        the pin itself, so neither counts.
        """
        unpinned = entry is not None and entry.unpin is not None
        return step in {Step.UPGRADE, Step.UNINSTALL} and package.pinned and not unpinned

    @staticmethod
    def _uninstall(package: Package) -> str | None:
        if package.is_installed:
            return None
        return STALE_PIN if package.pinned else NOT_INSTALLED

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
        if package.is_installed:
            return None
        if package.pinned:
            return STALE_PIN
        return None if queued.action is Action.INSTALL else NOT_INSTALLED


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

    def reason(self, step: Step, package: Package, pin: Pin | None) -> str | None:
        """Why ``step`` cannot join what ``package`` has queued, or None."""
        return QueueRules.reason(step, package, pin, self._entries.get(package.id))

    def add(
        self, step: Step, package: Package, pin: Pin | None, request: PinRequest | None = None
    ) -> str | None:
        """Queue ``step`` for ``package``; return why it was refused, or None.

        The step replaces whatever it contradicts (see :meth:`QueueEntry.replacing`),
        and queueing a step again leaves it queued. Replacing an unpin also
        drops an upgrade, which was queued for a package without its pin.

        Raises:
            ValueError: If a pin step comes without a request, or an unpin
                without a pin to remove.
        """
        reason = self.reason(step, package, pin)
        if reason is not None:
            return reason
        before = self._entries.get(package.id) or QueueEntry(package)
        entry = before.replacing(step)
        if step is Step.PIN:
            if request is None:
                msg = "A pin step needs a pin request"
                raise ValueError(msg)
            entry = replace(entry, package=package, pin=request)
        elif step is Step.UNPIN:
            entry = replace(entry, package=package, unpin=pin or Pin(package.id, PinKind.PINNING))
        else:
            entry = replace(entry, package=package, action=step.action)
        if step is Step.PIN and before.unpin is not None:
            entry = replace(entry, action=None)
        self._entries[package.id] = entry
        return None

    def remove(
        self, package_id: str, step: Step | None = None, pin: Pin | None = None
    ) -> tuple[Step, ...]:
        """Dequeue ``step`` (or everything) for ``package_id``; return every step removed.

        Steps that relied on ``step`` go too: the upgrade or uninstall of a
        package its unpin would free, which would otherwise override the pin
        unasked, or a pin on a package its install would add.
        """
        entry = self._entries.get(package_id)
        if entry is None or (step is not None and step not in entry.steps):
            return ()
        kept = QueueEntry(entry.package)
        if step is not None:
            for other in entry.steps:
                fits = QueueRules.reason(other, entry.package, pin, kept) is None
                relied = step is Step.UNPIN and other.action is not None
                if other is not step and fits and not relied:
                    kept = self._with(kept, entry, other)
        self._store(kept)
        return tuple(s for s in entry.steps if s not in kept.steps)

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
