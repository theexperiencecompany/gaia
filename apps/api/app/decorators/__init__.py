"""Decorators package for GAIA backend."""

from .caching import Cacheable, CacheInvalidator
from .documentation import with_doc
from .entitlements import (
    SubscriptionRequiredException,
    is_paid,
    require_active_subscription,
)
from .rate_limiting import (
    LangChainRateLimitError,
    clear_user_context,
    enforce_cost_budget,
    enforce_rate_limit,
    enforce_tiered_limit,
    enforce_turn_limits,
    get_current_rate_limit_info,
    limit_hit_exception,
    set_user_context,
    tiered_rate_limit,
    with_rate_limiting,
)

__all__ = [
    # Documentation
    "with_doc",
    "with_rate_limiting",
    "tiered_rate_limit",
    "enforce_rate_limit",
    "enforce_tiered_limit",
    "enforce_cost_budget",
    "enforce_turn_limits",
    "LangChainRateLimitError",
    "limit_hit_exception",
    "set_user_context",
    "clear_user_context",
    "get_current_rate_limit_info",
    # Caching
    "Cacheable",
    "CacheInvalidator",
    # Entitlements
    "SubscriptionRequiredException",
    "is_paid",
    "require_active_subscription",
]
