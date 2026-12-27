from mcp_zimbra.ratelimit import FailureLimiter


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def make(max_failures=3, window=60):
    clock = FakeClock()
    return FailureLimiter(max_failures, window, clock=clock), clock


def test_not_blocked_before_the_limit():
    limiter, _ = make()
    for _ in range(2):
        limiter.record_failure("a")
    assert not limiter.is_blocked("a")


def test_blocked_at_the_limit():
    limiter, _ = make()
    for _ in range(3):
        limiter.record_failure("a")
    assert limiter.is_blocked("a")


def test_keys_are_independent():
    limiter, _ = make()
    for _ in range(3):
        limiter.record_failure("a")
    assert not limiter.is_blocked("b")


def test_failures_expire_after_the_window():
    limiter, clock = make()
    for _ in range(3):
        limiter.record_failure("a")
    clock.now = 61
    assert not limiter.is_blocked("a")


def test_reset_clears_the_failures():
    limiter, _ = make()
    for _ in range(3):
        limiter.record_failure("a")
    limiter.reset("a")
    assert not limiter.is_blocked("a")


def test_empty_keys_are_dropped_to_save_memory():
    limiter, clock = make()
    limiter.record_failure("a")
    clock.now = 61
    limiter.is_blocked("a")
    assert "a" not in limiter.failures


def test_a_cancelled_failure_does_not_count():
    limiter, _ = make()
    for _ in range(3):
        limiter.record_failure("a")
    limiter.cancel_failure("a")
    assert not limiter.is_blocked("a")
    limiter.record_failure("a")
    assert limiter.is_blocked("a")


def test_cancel_without_any_failure():
    limiter, _ = make()
    limiter.cancel_failure("a")
    assert limiter.failures == {}
