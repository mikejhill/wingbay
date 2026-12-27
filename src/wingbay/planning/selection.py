"""Multi-select state for package lists, with the bulk-selection rules."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from wingbay.packages import Package


class Selection:
    """The set of selected package ids for one list.

    Bulk operations (select all, invert) skip pinned packages and packages
    whose installed version is unknown; the user can still toggle those one
    at a time.
    """

    def __init__(self, ids: Iterable[str] = ()) -> None:
        self._ids: set[str] = set(ids)

    def __contains__(self, package_id: object) -> bool:
        """True when ``package_id`` is selected."""
        return package_id in self._ids

    def __len__(self) -> int:
        """Number of selected packages."""
        return len(self._ids)

    @staticmethod
    def is_bulk_eligible(package: Package) -> bool:
        """True when select-all and invert may change ``package``."""
        return not package.pinned and not package.has_unknown_version

    def toggle(self, package_id: str) -> bool:
        """Flip one package and return whether it is now selected."""
        if package_id in self._ids:
            self._ids.remove(package_id)
            return False
        self._ids.add(package_id)
        return True

    def select_all(self, visible: Sequence[Package], *, everything: bool = False) -> None:
        """Select every eligible visible package, or every visible one with ``everything``."""
        self._ids.update(p.id for p in visible if everything or self.is_bulk_eligible(p))

    def clear(self, visible: Sequence[Package] | None = None) -> None:
        """Deselect the visible packages, or everything when none are given."""
        if visible is None:
            self._ids.clear()
            return
        self._ids.difference_update(p.id for p in visible)

    def invert(self, visible: Sequence[Package]) -> None:
        """Flip every eligible visible package."""
        for package in visible:
            if self.is_bulk_eligible(package):
                self.toggle(package.id)

    def retain(self, known: Iterable[str]) -> None:
        """Drop selected ids that are no longer listed, after a refresh."""
        self._ids.intersection_update(known)

    def ordered(self, packages: Sequence[Package]) -> list[Package]:
        """Return the selected packages in list order."""
        return [p for p in packages if p.id in self._ids]
