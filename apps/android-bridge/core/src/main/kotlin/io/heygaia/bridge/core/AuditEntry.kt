package io.heygaia.bridge.core

import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

enum class AuditKind {
    TOOL,
    EXEC,
    EVENT,
}

data class AuditRecord(
    val id: String,
    val occurredAtIso: String,
    val kind: AuditKind,
    val capability: String,
    val argSummary: String,
    val outcome: String,
)

interface AuditLogStore {
    suspend fun record(entry: AuditRecord)

    suspend fun listRecent(limit: Int = 200): List<AuditRecord>

    suspend fun clear()
}

class InMemoryAuditLogStore : AuditLogStore {
    private val mutex = Mutex()
    private val entries = mutableListOf<AuditRecord>()

    override suspend fun record(entry: AuditRecord) {
        mutex.withLock { entries.add(entry) }
    }

    override suspend fun listRecent(limit: Int): List<AuditRecord> = mutex.withLock {
        entries.asReversed().take(limit.coerceAtLeast(0))
    }

    override suspend fun clear() {
        mutex.withLock { entries.clear() }
    }
}

private val summarizeJson = Json { ignoreUnknownKeys = true }
private val whitespace = Regex("\\s+")

/**
 * Renders a compact, human-readable summary of a JSON arguments object without
 * echoing entire payloads into the audit log. Nested values are elided so long
 * blobs (SMS bodies, file contents) never dominate the record.
 */
fun summarizeArgs(argsJson: String, maxChars: Int = 200): String {
    if (maxChars <= 0) return ""
    val trimmed = argsJson.trim()
    if (trimmed.isEmpty()) return ""

    val summary = runCatching { summarizeElement(summarizeJson.parseToJsonElement(trimmed)) }
        .getOrElse { trimmed.replace(whitespace, " ") }
    return truncate(summary, maxChars)
}

private fun summarizeElement(element: JsonElement): String = when (element) {
    is JsonObject -> element.entries.joinToString(", ") { (key, value) -> "$key=${summarizeValue(value)}" }
    else -> summarizeValue(element)
}

private fun summarizeValue(value: JsonElement): String = when (value) {
    is JsonPrimitive -> if (value.isString) value.contentOrNull.orEmpty() else value.content
    is JsonArray -> "[${value.size}]"
    is JsonObject -> "{...}"
}

private fun truncate(text: String, maxChars: Int): String = when {
    text.length <= maxChars -> text
    maxChars <= 3 -> text.take(maxChars)
    else -> text.take(maxChars - 3) + "..."
}
