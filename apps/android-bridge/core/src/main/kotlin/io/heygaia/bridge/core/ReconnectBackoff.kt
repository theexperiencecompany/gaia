package io.heygaia.bridge.core

import kotlin.math.min
import kotlin.random.Random

class ReconnectBackoff(
    private val minMs: Long = DEFAULT_MIN_MS,
    private val maxMs: Long = DEFAULT_MAX_MS,
    private val spreadMs: Long = DEFAULT_SPREAD_MS,
    private val random: Random = Random.Default,
) {
    init {
        require(minMs >= 0) { "minMs must be non-negative" }
        require(maxMs >= minMs) { "maxMs must be >= minMs" }
        require(spreadMs >= minMs) { "spreadMs must be >= minMs" }
    }

    fun nextDelayMs(attempt: Int): Long {
        require(attempt >= 0) { "attempt must be non-negative" }
        if (attempt == 0) {
            return random.nextLong(minMs, spreadMs + 1)
        }
        val shift = min(attempt, MAX_SHIFT)
        val rawCap = minMs shl shift
        val cap = if (rawCap <= 0L || rawCap > maxMs) maxMs else rawCap
        return random.nextLong(0L, cap + 1)
    }

    companion object {
        const val DEFAULT_MIN_MS: Long = 500L
        const val DEFAULT_MAX_MS: Long = 60_000L
        const val DEFAULT_SPREAD_MS: Long = 5_000L
        private const val MAX_SHIFT: Int = 30
    }
}
