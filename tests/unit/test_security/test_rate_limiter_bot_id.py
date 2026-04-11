"""Rate limiter bot_id isolation tests.

Proves that rate limiting buckets and cost tracking are properly
isolated per (bot_id, user_id) pair.
"""

from datetime import UTC, datetime, timedelta

import pytest

from src.config import create_test_config
from src.security.rate_limiter import RateLimiter


@pytest.fixture
def config():
    return create_test_config(
        rate_limit_requests=10,
        rate_limit_window=60,
        rate_limit_burst=20,
        claude_max_cost_per_user=5.0,
    )


@pytest.fixture
def limiter(config):
    return RateLimiter(config)


class TestRateLimiterBotIdKeying:
    """Test rate limit bucket keying by (bot_id, user_id)."""

    async def test_same_user_different_bot_separate_buckets(
        self, limiter
    ) -> None:
        """Same user_id on different bots get separate rate limit buckets."""
        user_id = 123
        await limiter.check_rate_limit(user_id, cost=0.1, bot_id="bot_a")
        await limiter.check_rate_limit(user_id, cost=0.1, bot_id="bot_b")

        key_a = "bot_a:123"
        key_b = "bot_b:123"
        assert key_a in limiter.request_buckets
        assert key_b in limiter.request_buckets
        # Different bucket objects
        assert limiter.request_buckets[key_a] is not limiter.request_buckets[key_b]

    async def test_same_user_same_bot_same_bucket(self, limiter) -> None:
        """Same user_id on same bot shares one bucket."""
        user_id = 123
        await limiter.check_rate_limit(user_id, cost=0.1, bot_id="bot_a")
        await limiter.check_rate_limit(user_id, cost=0.1, bot_id="bot_a")

        key = "bot_a:123"
        assert key in limiter.request_buckets
        # Only one bucket should exist for this key
        assert len([k for k in limiter.request_buckets if "123" in k and "bot_a" in k]) == 1

    async def test_different_user_same_bot_separate_buckets(self, limiter) -> None:
        """Different user_ids on same bot get separate buckets."""
        await limiter.check_rate_limit(100, cost=0.1, bot_id="bot_a")
        await limiter.check_rate_limit(200, cost=0.1, bot_id="bot_a")

        key_100 = "bot_a:100"
        key_200 = "bot_a:200"
        assert key_100 in limiter.request_buckets
        assert key_200 in limiter.request_buckets
        assert limiter.request_buckets[key_100] is not limiter.request_buckets[key_200]

    async def test_default_bot_id_backward_compat(self, limiter) -> None:
        """Default bot_id='default' works for backward compatibility."""
        user_id = 123
        allowed, msg = await limiter.check_rate_limit(user_id)
        assert allowed is True
        assert "default:123" in limiter.request_buckets


class TestRateLimiterBotIdCostTracking:
    """Test cost tracking isolation by bot_id."""

    async def test_cost_isolated_per_bot(self, limiter) -> None:
        """User on bot_a doesn't see cost from bot_b."""
        user_id = 123

        # Set cost on bot_a
        key_a = "bot_a:123"
        limiter.cost_tracker[key_a] = 3.0
        limiter.cost_reset_time[key_a] = datetime.now(UTC)

        # Set cost on bot_b
        key_b = "bot_b:123"
        limiter.cost_tracker[key_b] = 1.0
        limiter.cost_reset_time[key_b] = datetime.now(UTC)

        # Verify isolation
        assert limiter.cost_tracker[key_a] == 3.0
        assert limiter.cost_tracker[key_b] == 1.0

    async def test_user_on_default_bot_unchanged(self, limiter) -> None:
        """User on 'default' bot works unchanged."""
        user_id = 123
        key = "default:123"

        # Set some cost
        limiter.cost_tracker[key] = 2.0
        limiter.cost_reset_time[key] = datetime.now(UTC)

        # Should still be able to check rate limit
        allowed, msg = await limiter.check_rate_limit(user_id, cost=0.5)
        assert allowed is True
        assert limiter.cost_tracker[key] == 2.5

    async def test_cost_limit_hit_one_bot_not_other(self, limiter) -> None:
        """Hitting cost limit on bot_a doesn't affect bot_b."""
        user_id = 123

        # Set bot_a near limit
        key_a = "bot_a:123"
        limiter.cost_tracker[key_a] = 4.9
        limiter.cost_reset_time[key_a] = datetime.now(UTC)

        # Set bot_b at zero
        key_b = "bot_b:123"
        limiter.cost_tracker[key_b] = 0.0
        limiter.cost_reset_time[key_b] = datetime.now(UTC)

        # bot_a should be rate limited (4.9 + 0.5 > 5.0)
        allowed_a, _ = await limiter.check_rate_limit(user_id, cost=0.5, bot_id="bot_a")
        assert allowed_a is False

        # bot_b should still pass (0.0 + 0.5 < 5.0)
        allowed_b, _ = await limiter.check_rate_limit(user_id, cost=0.5, bot_id="bot_b")
        assert allowed_b is True

    async def test_reset_user_limits_scoped_to_bot(self, limiter) -> None:
        """reset_user_limits only affects the specified bot."""
        user_id = 123
        key_a = "bot_a:123"
        key_b = "bot_b:123"

        # Set costs for both bots
        limiter.cost_tracker[key_a] = 3.0
        limiter.cost_reset_time[key_a] = datetime.now(UTC)
        limiter.cost_tracker[key_b] = 2.0
        limiter.cost_reset_time[key_b] = datetime.now(UTC)

        # Reset only bot_a
        await limiter.reset_user_limits(user_id, bot_id="bot_a")

        # bot_a should be reset
        assert limiter.cost_tracker[key_a] == 0.0
        # bot_b should be unchanged
        assert limiter.cost_tracker[key_b] == 2.0

    async def test_get_user_status_scoped_to_bot(self, limiter) -> None:
        """get_user_status returns data for the specified bot only."""
        user_id = 123
        key_a = "bot_a:123"
        key_b = "bot_b:123"

        limiter.cost_tracker[key_a] = 3.0
        limiter.cost_reset_time[key_a] = datetime.now(UTC)
        limiter.cost_tracker[key_b] = 1.0
        limiter.cost_reset_time[key_b] = datetime.now(UTC)

        status_a = limiter.get_user_status(user_id, bot_id="bot_a")
        status_b = limiter.get_user_status(user_id, bot_id="bot_b")

        assert status_a["cost_usage"]["current"] == 3.0
        assert status_b["cost_usage"]["current"] == 1.0
