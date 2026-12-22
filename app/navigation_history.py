"""Browser-style back/forward stack for reading navigation."""

from __future__ import annotations

from dataclasses import dataclass

# Pixel slack shared with the renderer's anchor restore, so a poll that
# reports a scroll a couple of pixels off does not create a duplicate entry.
SCROLL_TOLERANCE = 2
DEFAULT_LIMIT = 50


@dataclass(frozen=True)
class Location:
    """One visited reading place. PDF *position* is a zero-based page."""

    path: str
    kind: str
    position: int
    anchor: str = ""

    def same_place(self, other: Location) -> bool:
        if self.path != other.path or self.kind != other.kind:
            return False
        if self.kind == "pdf":
            return self.position == other.position
        return abs(self.position - other.position) <= SCROLL_TOLERANCE


class NavigationHistory:
    """Back stack plus a forward stack that truncates on a new jump.

    ``record`` stores the place being left. Consecutive records of the same
    place are ignored and do not discard the forward stack. A genuinely new
    departure clears forward entries, matching a browser history.
    """

    def __init__(self, limit: int = DEFAULT_LIMIT):
        self.limit = max(1, int(limit))
        self.back: list[Location] = []
        self.forward: list[Location] = []

    def can_back(self) -> bool:
        return bool(self.back)

    def can_forward(self) -> bool:
        return bool(self.forward)

    def record(self, leaving: Location | None) -> None:
        if leaving is None or not leaving.path:
            return
        if self.back and self.back[-1].same_place(leaving):
            return
        self.forward.clear()
        self.back.append(leaving)
        overflow = len(self.back) - self.limit
        if overflow > 0:
            del self.back[:overflow]

    def retreat(self, current: Location | None) -> Location | None:
        """Move to the previous place, keeping *current* available via forward."""
        if not self.back:
            return None
        self._push_forward(current)
        return self.back.pop()

    def advance(self, current: Location | None) -> Location | None:
        """Move to the next place, keeping *current* available via back."""
        if not self.forward:
            return None
        self._push_back(current)
        return self.forward.pop()

    def _push_back(self, location: Location | None) -> None:
        if location is None or not location.path:
            return
        if self.back and self.back[-1].same_place(location):
            return
        self.back.append(location)
        overflow = len(self.back) - self.limit
        if overflow > 0:
            del self.back[:overflow]

    def _push_forward(self, location: Location | None) -> None:
        if location is None or not location.path:
            return
        if self.forward and self.forward[-1].same_place(location):
            return
        self.forward.append(location)
