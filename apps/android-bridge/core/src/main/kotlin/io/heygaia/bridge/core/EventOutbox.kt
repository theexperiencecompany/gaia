package io.heygaia.bridge.core

import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

data class QueuedEvent(
    val id: String,
    val type: String,
    val occurredAt: String,
    val dataJson: String,
)

interface EventOutboxStore {
    suspend fun enqueue(event: QueuedEvent)

    suspend fun listOrdered(limit: Int = 200): List<QueuedEvent>

    suspend fun deleteById(id: String)

    suspend fun count(): Int
}

class InMemoryEventOutboxStore : EventOutboxStore {
    private data class Entry(val sequence: Long, val event: QueuedEvent)

    private val mutex = Mutex()
    private var nextSequence = 0L
    private val entries = mutableListOf<Entry>()

    override suspend fun enqueue(event: QueuedEvent) {
        mutex.withLock {
            entries.add(Entry(sequence = nextSequence++, event = event))
        }
    }

    override suspend fun listOrdered(limit: Int): List<QueuedEvent> = mutex.withLock {
        entries
            .sortedWith(compareBy<Entry>({ it.event.occurredAt }, { it.sequence }))
            .take(limit.coerceAtLeast(0))
            .map { it.event }
    }

    override suspend fun deleteById(id: String) {
        mutex.withLock { entries.removeAll { it.event.id == id } }
    }

    override suspend fun count(): Int = mutex.withLock { entries.size }
}

/**
 * Durable delivery pipeline for device events. Events are persisted before any
 * delivery attempt so a dropped socket can never lose one, then flushed in
 * `occurred_at` order on (re)connect.
 */
class EventPipeline(
    private val store: EventOutboxStore,
    private val onAudit: suspend (AuditRecord) -> Unit = {},
) {
    private val mutex = Mutex()
    private var subscribedTypes: Set<String> = emptySet()

    suspend fun setSubscribedTypes(types: Collection<String>) {
        mutex.withLock { subscribedTypes = types.toSet() }
    }

    suspend fun emitOrQueue(
        id: String,
        type: String,
        occurredAt: String,
        dataJson: String,
        sender: suspend (QueuedEvent) -> Boolean,
    ) {
        val subscribed = mutex.withLock { type in subscribedTypes }
        if (!subscribed) return

        val event = QueuedEvent(id = id, type = type, occurredAt = occurredAt, dataJson = dataJson)
        store.enqueue(event)

        if (sender(event)) {
            store.deleteById(id)
            onAudit(auditFor(event, outcome = "sent"))
        } else {
            onAudit(auditFor(event, outcome = "queued"))
        }
    }

    suspend fun onAck(id: String) {
        store.deleteById(id)
    }

    suspend fun flushPending(sender: suspend (QueuedEvent) -> Boolean) {
        for (event in store.listOrdered()) {
            if (!sender(event)) {
                onAudit(auditFor(event, outcome = "flush_failed"))
                return
            }
            store.deleteById(event.id)
            onAudit(auditFor(event, outcome = "flushed"))
        }
    }

    private fun auditFor(event: QueuedEvent, outcome: String): AuditRecord = AuditRecord(
        id = event.id,
        occurredAtIso = event.occurredAt,
        kind = AuditKind.EVENT,
        capability = event.type,
        argSummary = summarizeArgs(event.dataJson),
        outcome = outcome,
    )
}
