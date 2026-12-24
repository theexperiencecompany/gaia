"""Startup and warmup constants.

This module centralizes constants related to process startup and background
warmup.

Notes:
- Keep warmup concurrency low by default. These tasks may build agent graphs,
  connect to multiple services, and perform indexing.
- When adjusting concurrency, consider CPU, memory, and downstream rate limits.
"""

# Background warmup for all registered providers, run after the server starts
# accepting requests; kept modest to avoid CPU/memory spikes from compiling
# multiple agent graphs at once.
PROD_PROVIDER_WARMUP_CONCURRENCY = 5


# Auto-initialized providers are typically a smaller subset (core services).
# We run these with similar concurrency so they complete quickly.
AUTO_PROVIDER_CONCURRENCY = 5

# How long a shutting-down process lets its detached tasks (a memory being stored, a cost
# record, a title) finish, then how long a cancelled one gets to clean up.
BACKGROUND_DRAIN_GRACE_SECONDS = 10.0
BACKGROUND_CANCEL_SECONDS = 2.0
