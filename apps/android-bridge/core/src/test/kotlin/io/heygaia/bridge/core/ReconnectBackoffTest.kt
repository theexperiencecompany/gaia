package io.heygaia.bridge.core

import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertTrue

class ReconnectBackoffTest {
    @Test
    fun `first reconnect uses jittered spread window and grows exponentially up to max`() {
        val backoff = ReconnectBackoff(
            minMs = 500L,
            maxMs = 60_000L,
            spreadMs = 5_000L,
            random = Random(42),
        )

        repeat(20) {
            val first = backoff.nextDelayMs(0)
            assertTrue(first in 500L..5_000L, "Expected attempt 0 in [500, 5000], got $first")
        }

        val attempt1 = backoff.nextDelayMs(1)
        assertTrue(attempt1 in 0L..1_000L)

        val attempt4 = backoff.nextDelayMs(4)
        assertTrue(attempt4 in 0L..8_000L)

        val highAttempt = backoff.nextDelayMs(50)
        assertTrue(highAttempt in 0L..60_000L)
    }
}
