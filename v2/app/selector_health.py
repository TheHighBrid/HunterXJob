"""Advisory selector health tracking.

Selector health is a *ranking* signal only.  It may order candidate CSS
selectors so the browser filler tries recently-successful selectors first, but
it can never grant execution permission, skip a submission gate, hide a
challenge/CAPTCHA wall, or override operational controls.  Health data never
authorises an action by itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

RANKING_IS_ADVISORY = True


@dataclass(frozen=True, slots=True)
class SelectorObservation:
    adapter: str
    step: str
    selector: str
    success: bool
    error_type: str | None = None
    observed_at: datetime | None = None


@dataclass(slots=True)
class SelectorHealth:
    adapter: str
    step: str
    selector: str
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    last_error_type: str = ""
    last_observed_at: datetime | None = None

    @property
    def success_rate(self) -> float:
        return self.successes / self.attempts if self.attempts else 0.0

    def score(self) -> float:
        """Return a smoothed 0..1 ranking score (higher is healthier)."""
        # Laplace smoothing keeps an unknown selector at 0.5 instead of 0 or 1.
        smoothed = (self.successes + 1.0) / (self.attempts + 2.0)
        streak_penalty = min(0.5, 0.1 * self.consecutive_failures)
        return round(max(0.0, min(1.0, smoothed - streak_penalty)), 6)


@dataclass(slots=True)
class SelectorHealthTracker:
    """In-memory tracker for advisory selector ordering."""

    _records: dict[tuple[str, str, str], SelectorHealth] = field(default_factory=dict)

    @staticmethod
    def _key(adapter: str, step: str, selector: str) -> tuple[str, str, str]:
        return (adapter.strip().lower(), step.strip().lower(), selector.strip())

    def record(self, observation: SelectorObservation) -> SelectorHealth:
        key = self._key(observation.adapter, observation.step, observation.selector)
        health = self._records.get(key)
        if health is None:
            health = SelectorHealth(
                adapter=key[0],
                step=key[1],
                selector=key[2],
            )
            self._records[key] = health
        health.attempts += 1
        health.last_observed_at = observation.observed_at or datetime.now(UTC)
        if observation.success:
            health.successes += 1
            health.consecutive_failures = 0
            health.last_error_type = ""
        else:
            health.failures += 1
            health.consecutive_failures += 1
            health.last_error_type = observation.error_type or ""
        return health

    def health(self, adapter: str, step: str, selector: str) -> SelectorHealth | None:
        return self._records.get(self._key(adapter, step, selector))

    def score(self, adapter: str, step: str, selector: str) -> float:
        health = self.health(adapter, step, selector)
        return health.score() if health is not None else 0.5

    def rank(self, adapter: str, step: str, selectors: list[str] | tuple[str, ...]) -> list[str]:
        """Return selectors ordered by health score, preserving input order on ties.

        This is advisory ordering only.  The returned list never implies that a
        selector or the underlying automation action is permitted.
        """
        unique: list[str] = []
        seen: set[str] = set()
        for selector in selectors:
            cleaned = selector.strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            unique.append(cleaned)
        indexed = list(enumerate(unique))
        indexed.sort(key=lambda item: (-self.score(adapter, step, item[1]), item[0]))
        return [selector for _, selector in indexed]

    def ranked_with_scores(
        self,
        adapter: str,
        step: str,
        selectors: list[str] | tuple[str, ...],
    ) -> list[tuple[str, float]]:
        return [(selector, self.score(adapter, step, selector)) for selector in self.rank(adapter, step, selectors)]


__all__ = [
    "RANKING_IS_ADVISORY",
    "SelectorHealth",
    "SelectorHealthTracker",
    "SelectorObservation",
]
