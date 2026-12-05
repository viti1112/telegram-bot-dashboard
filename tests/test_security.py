from app.security import LoginRateLimiter


def test_login_rate_limiter_blocks_and_resets_after_success():
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=60)

    assert limiter.record_result("client", False) == 0
    assert limiter.record_result("client", True) == 0
    assert limiter.record_result("client", False) == 0
    assert limiter.record_result("client", False) == 0
    assert limiter.record_result("client", False) > 0


def test_login_rate_limiter_expires_old_failures(monkeypatch):
    now = 100.0
    monkeypatch.setattr("app.security.time.monotonic", lambda: now)
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=10)

    assert limiter.record_result("client", False) == 0
    now += 1
    assert limiter.record_result("client", False) == 0
    assert limiter.record_result("client", False) > 0

    now += 10
    assert limiter.record_result("client", False) == 0
