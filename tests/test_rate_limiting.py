"""Named rate limiters and the ``RateLimited`` job middleware."""

import warnings
from collections.abc import Iterator

import pytest
from django.core.cache import cache

from fiction_kit import rate_limiting
from fiction_kit.queue.jobs import ReleaseRequested
from fiction_kit.queue.middleware import RateLimited
from fiction_kit.rate_limiting import RELEASE_PADDING, Limit, RateLimiter
from tests.testapp import jobs
from tests.testapp.jobs import LimitedJob

pytestmark = pytest.mark.usefixtures("job_log")

# Midnight UTC on a day boundary, so every window (second to day) starts exactly here.
START = 86_400.0 * 12_000


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def limiter(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> Iterator[RateLimiter]:
    """A fresh registry with a controllable clock, used by RateLimited, and an empty cache."""
    fresh = RateLimiter(clock=clock)
    monkeypatch.setattr(rate_limiting, "rate_limiter", fresh)
    cache.clear()
    yield fresh
    cache.clear()


def run(job: LimitedJob) -> None:
    (limited,) = job.middleware()
    limited.handle(job, lambda j: j.handle())


def released_after(job: LimitedJob) -> float:
    with pytest.raises(ReleaseRequested) as release:
        run(job)
    return release.value.delay


def ran() -> list[object]:
    return [value for name, value in jobs.handled if name == "limited"]


# --- Limit -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limit", "max_attempts", "decay"),
    [
        (Limit.per_second(5), 5, 1),
        (Limit.per_minute(10), 10, 60),
        (Limit.per_minutes(5, 10), 10, 300),
        (Limit.per_hour(3), 3, 3600),
        (Limit.per_day(1), 1, 86_400),
    ],
)
def test_limits_mirror_laravels(limit: Limit, max_attempts: int, decay: int) -> None:
    assert (limit.max_attempts, limit.decay_seconds, limit.key) == (max_attempts, decay, "")


def test_by_segments_a_limit() -> None:
    assert Limit.per_minute(1).by("user-7").key == "user-7"
    assert Limit.per_minute(1).by(7).key == "7"


@pytest.mark.parametrize(
    ("build", "error"),
    [
        (lambda: Limit.per_minute(0), ValueError),
        (lambda: Limit.per_minute(True), TypeError),
        (lambda: Limit.per_minutes(0, 1), ValueError),
        (lambda: Limit.per_minute(1).by(1.5), TypeError),  # type: ignore[arg-type]  # invalid on purpose
    ],
)
def test_invalid_limits_are_rejected(build: object, error: type[Exception]) -> None:
    with pytest.raises(error):
        build()  # type: ignore[operator]  # each param is a zero-argument callable


# --- The registry ------------------------------------------------------------------------


def test_an_unknown_limiter_fails_with_a_suggestion(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))

    with pytest.raises(ValueError, match="Unknown rate limiter 'test'. Did you mean 'tests'"):
        run(LimitedJob("x", limiter="test"))


def test_redefining_a_limiter_replaces_it(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))
    limiter.define("tests", lambda job: Limit.none())

    for value in "abc":
        run(LimitedJob(value))

    assert ran() == ["a", "b", "c"]


@pytest.mark.parametrize(
    ("name", "callback", "error"),
    [("", lambda job: None, ValueError), (5, lambda job: None, TypeError), ("x", 5, TypeError)],
)
def test_define_checks_its_arguments(
    limiter: RateLimiter, name: object, callback: object, error: type[Exception]
) -> None:
    with pytest.raises(error):
        limiter.define(name, callback)  # type: ignore[arg-type]  # invalid on purpose


def test_a_callback_returning_something_else_fails(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: 5)  # type: ignore[arg-type,return-value]  # invalid on purpose

    with pytest.raises(TypeError, match="rate limiter 'tests' must return a Limit"):
        run(LimitedJob("x"))


# --- RateLimited -------------------------------------------------------------------------


def test_jobs_within_the_limit_run(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(2))

    run(LimitedJob("a"))
    run(LimitedJob("b"))

    assert ran() == ["a", "b"]


def test_a_job_over_the_limit_is_released_until_the_window_resets(
    limiter: RateLimiter, clock: Clock
) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(2))
    run(LimitedJob("a"))
    clock.now += 20
    run(LimitedJob("b"))
    clock.now += 10

    # The minute window started at START: 30 s left, plus Laravel's padding.
    assert released_after(LimitedJob("c")) == 30 + RELEASE_PADDING
    assert ran() == ["a", "b"]


def test_dont_release_drops_a_job_over_the_limit(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))
    run(LimitedJob("a"))

    run(LimitedJob("dropped", dont_release=True))

    assert ran() == ["a"]


def test_by_keeps_separate_counts(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.per_hour(1).by(job.value))  # type: ignore[attr-defined]  # LimitedJob has value

    run(LimitedJob("user-1"))
    run(LimitedJob("user-2"))

    assert ran() == ["user-1", "user-2"]
    assert released_after(LimitedJob("user-1")) == 3600 + RELEASE_PADDING


def test_limiters_with_the_same_key_dont_share_counts(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))
    limiter.define("other", lambda job: Limit.per_minute(1))

    run(LimitedJob("a"))
    run(LimitedJob("b", limiter="other"))

    assert ran() == ["a", "b"]


def test_every_limit_in_a_list_applies(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: [Limit.per_minute(5), Limit.per_hour(2).by("hourly")])

    run(LimitedJob("a"))
    run(LimitedJob("b"))

    assert released_after(LimitedJob("c")) == 3600 + RELEASE_PADDING


def test_a_new_window_starts_a_new_count(limiter: RateLimiter, clock: Clock) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))
    run(LimitedJob("a"))
    clock.now += 60

    run(LimitedJob("b"))

    assert ran() == ["a", "b"]


def test_a_blocked_job_doesnt_use_up_the_other_limits(limiter: RateLimiter, clock: Clock) -> None:
    limiter.define("tests", lambda job: [Limit.per_hour(3), Limit.per_minute(1).by("burst")])
    run(LimitedJob("a"))
    released_after(LimitedJob("blocked-1"))
    released_after(LimitedJob("blocked-2"))
    clock.now += 60
    run(LimitedJob("b"))
    clock.now += 60
    run(LimitedJob("c"))
    clock.now += 60

    # Only the three jobs that ran counted against the hour: the fourth waits for it.
    assert released_after(LimitedJob("d")) == 3600 - 180 + RELEASE_PADDING
    assert ran() == ["a", "b", "c"]


def test_a_slot_taken_by_another_worker_since_the_check_blocks_the_job(
    limiter: RateLimiter, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))
    run(LimitedJob("a"))
    # This worker's check reads a stale 0, as if it ran just before another worker's hit.
    monkeypatch.setattr(cache, "get", lambda key, default=None, version=None: default)

    assert released_after(LimitedJob("b")) > 0
    assert ran() == ["a"]


@pytest.mark.parametrize("name", ["", 5])
def test_rate_limited_needs_a_limiter_name(name: object) -> None:
    with pytest.raises(TypeError, match="needs a rate limiter name"):
        RateLimited(name)  # type: ignore[arg-type]  # invalid on purpose


def test_limit_none_never_blocks(limiter: RateLimiter) -> None:
    limiter.define("tests", lambda job: Limit.none())

    for value in "abcde":
        run(LimitedJob(value))

    assert len(ran()) == 5


def test_keys_are_safe_for_any_cache_backend(limiter: RateLimiter) -> None:
    unsafe = "user@example.com with spaces " * 20  # long, with spaces: invalid for memcached
    limiter.define("tests", lambda job: Limit.per_minute(1).by(unsafe))

    with warnings.catch_warnings():
        warnings.simplefilter("error")  # Django warns (CacheKeyWarning) on unsafe keys
        run(LimitedJob("a"))


def test_a_counter_that_expires_between_calls_is_recreated(
    limiter: RateLimiter, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter.define("tests", lambda job: Limit.per_minute(1))
    incr = cache.incr
    calls = {"count": 0}

    def flaky_incr(key: str, delta: int = 1, version: int | None = None) -> int:
        calls["count"] += 1
        if calls["count"] == 1:
            cache.delete(key)  # expired just before the increment
        return incr(key, delta, version)

    monkeypatch.setattr(cache, "incr", flaky_incr)

    run(LimitedJob("a"))

    assert ran() == ["a"]
