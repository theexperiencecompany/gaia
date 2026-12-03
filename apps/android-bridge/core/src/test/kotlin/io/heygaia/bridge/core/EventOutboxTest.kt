package io.heygaia.bridge.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest

class EventOutboxTest {
    private fun event(
        id: String,
        occurredAt: String,
        type: String = "sms.received",
        dataJson: String = "{}",
    ) = QueuedEvent(id = id, type = type, occurredAt = occurredAt, dataJson = dataJson)

    @Test
    fun `in-memory store orders by occurred_at then insertion and deletes by id`() = runTest {
        val store = InMemoryEventOutboxStore()
        store.enqueue(event("b", "2026-01-02T00:00:00Z"))
        store.enqueue(event("a", "2026-01-01T00:00:00Z"))
        store.enqueue(event("c", "2026-01-02T00:00:00Z"))

        assertEquals(listOf("a", "b", "c"), store.listOrdered().map { it.id })
        assertEquals(3, store.count())
        assertEquals(listOf("a", "b"), store.listOrdered(limit = 2).map { it.id })

        store.deleteById("b")
        assertEquals(listOf("a", "c"), store.listOrdered().map { it.id })
        assertEquals(2, store.count())
    }

    @Test
    fun `ignores events whose type is not subscribed`() = runTest {
        val store = InMemoryEventOutboxStore()
        val sent = mutableListOf<String>()
        val pipeline = EventPipeline(store)
        pipeline.setSubscribedTypes(listOf("sms.received"))

        pipeline.emitOrQueue("1", "notification.posted", "2026-01-01T00:00:00Z", "{}") {
            sent.add(it.id)
            true
        }

        assertTrue(sent.isEmpty())
        assertEquals(0, store.count())
    }

    @Test
    fun `persists before sending and deletes on success`() = runTest {
        val store = InMemoryEventOutboxStore()
        val audits = mutableListOf<AuditRecord>()
        val pipeline = EventPipeline(store) { audits.add(it) }
        pipeline.setSubscribedTypes(setOf("sms.received"))

        pipeline.emitOrQueue("evt-1", "sms.received", "2026-01-01T00:00:00Z", """{"sender":"+1"}""") { queued ->
            assertEquals(1, store.count())
            assertEquals("""{"sender":"+1"}""", queued.dataJson)
            true
        }

        assertEquals(0, store.count())
        assertEquals("sent", audits.single().outcome)
        assertEquals(AuditKind.EVENT, audits.single().kind)
        assertEquals("sms.received", audits.single().capability)
    }

    @Test
    fun `keeps event queued when delivery fails`() = runTest {
        val store = InMemoryEventOutboxStore()
        val audits = mutableListOf<AuditRecord>()
        val pipeline = EventPipeline(store) { audits.add(it) }
        pipeline.setSubscribedTypes(listOf("sms.received"))

        pipeline.emitOrQueue("evt-1", "sms.received", "2026-01-01T00:00:00Z", "{}") { false }

        assertEquals(listOf("evt-1"), store.listOrdered().map { it.id })
        assertEquals("queued", audits.single().outcome)
    }

    @Test
    fun `onAck removes the acknowledged event`() = runTest {
        val store = InMemoryEventOutboxStore()
        store.enqueue(event("evt-1", "2026-01-01T00:00:00Z"))
        val pipeline = EventPipeline(store)

        pipeline.onAck("evt-1")

        assertEquals(0, store.count())
    }

    @Test
    fun `flushPending sends in occurred_at order and stops at the first failure`() = runTest {
        val store = InMemoryEventOutboxStore()
        store.enqueue(event("b", "2026-01-02T00:00:00Z"))
        store.enqueue(event("a", "2026-01-01T00:00:00Z"))
        store.enqueue(event("c", "2026-01-03T00:00:00Z"))
        val pipeline = EventPipeline(store)

        val attempted = mutableListOf<String>()
        pipeline.flushPending { queued ->
            attempted.add(queued.id)
            queued.id != "b"
        }

        assertEquals(listOf("a", "b"), attempted)
        assertEquals(listOf("b", "c"), store.listOrdered().map { it.id })
    }
}
