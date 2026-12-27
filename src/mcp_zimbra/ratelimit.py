import time
from collections import deque
from collections.abc import Callable


class FailureLimiter:
    """Block a key after too many failures inside a sliding time window."""

    def __init__(
        self,
        max_failures: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._clock = clock
        self.failures: dict[str, deque[float]] = {}

    def _purge(self, key: str) -> deque[float]:
        times = self.failures.get(key, deque())
        limit = self._clock() - self.window_seconds
        while times and times[0] <= limit:
            times.popleft()
        if not times:
            self.failures.pop(key, None)
        return times

    def is_blocked(self, key: str) -> bool:
        return len(self._purge(key)) >= self.max_failures

    def record_failure(self, key: str) -> None:
        self._purge(key)
        self.failures.setdefault(key, deque()).append(self._clock())

    def cancel_failure(self, key: str) -> None:
        """Take back the last failure, when the attempt did not really fail."""
        times = self._purge(key)
        if times:
            times.pop()
        if not times:
            self.failures.pop(key, None)

    def reset(self, key: str) -> None:
        self.failures.pop(key, None)

class SendLimiter(FailureLimiter):
    """Same sliding window as FailureLimiter, but it counts sent emails."""

    record_send = FailureLimiter.record_failure
    cancel_send = FailureLimiter.cancel_failure
