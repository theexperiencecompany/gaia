"""App-wide request ceilings per caller, set from production's 14-day per-minute peaks (Loki)."""

#: Signed-in users, per user id: p99.9 50/min, max 51.
SIGNED_IN_USER_PER_MINUTE = 300
#: Signed-out callers, per address: busiest-window max 18/min.
ANONYMOUS_VIEWER_PER_MINUTE = 120
#: GAIA's web server, per address presenting INTERNAL_API_TOKEN: max 459/min. Bounds a leaked token.
INTERNAL_SOURCE_PER_MINUTE = 2000
#: A webhook sender, per address: one mailbox's burst reached 2,300/min (2026-12-24). Its signature is the check.
WEBHOOK_SENDER_PER_MINUTE = 6000
