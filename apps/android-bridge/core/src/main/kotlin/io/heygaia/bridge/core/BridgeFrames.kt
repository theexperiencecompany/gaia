package io.heygaia.bridge.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

sealed interface IncomingBridgeFrame {
    data object Ping : IncomingBridgeFrame

    data class McpOpen(
        val sid: String,
        val server: String,
        val pod: String,
    ) : IncomingBridgeFrame

    data class McpClose(
        val sid: String,
    ) : IncomingBridgeFrame

    data class McpMsg(
        val sid: String,
        val data: String,
        val pod: String?,
    ) : IncomingBridgeFrame

    data class ExecOpen(
        val sid: String,
        val command: String,
        val cwd: String?,
        val pod: String,
    ) : IncomingBridgeFrame

    data class EventsSubscribe(
        val types: List<String>,
    ) : IncomingBridgeFrame

    data class EventAck(
        val id: String,
    ) : IncomingBridgeFrame

    data object Revoke : IncomingBridgeFrame

    data class ServerRemove(
        val server: String?,
    ) : IncomingBridgeFrame

    data class Unknown(
        val type: String?,
        val raw: JsonObject,
    ) : IncomingBridgeFrame
}

object BridgeFrameCodec {
    private val json = Json { ignoreUnknownKeys = true }

    fun decodeIncoming(
        rawText: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): IncomingBridgeFrame {
        val obj = json.parseToJsonElement(rawText).jsonObject
        val type = obj.stringField("t")
        return when (type) {
            frames.ping -> IncomingBridgeFrame.Ping
            frames.mcpOpen -> IncomingBridgeFrame.McpOpen(
                sid = obj.requireStringField("sid"),
                server = obj.requireStringField("server"),
                pod = obj.requireStringField("pod"),
            )
            frames.mcpClose -> IncomingBridgeFrame.McpClose(
                sid = obj.requireStringField("sid"),
            )
            frames.mcpMsg -> IncomingBridgeFrame.McpMsg(
                sid = obj.requireStringField("sid"),
                data = obj.requireStringField("data"),
                pod = obj.stringField("pod"),
            )
            frames.execOpen -> IncomingBridgeFrame.ExecOpen(
                sid = obj.requireStringField("sid"),
                command = obj.requireStringField("command"),
                cwd = obj.stringField("cwd"),
                pod = obj.requireStringField("pod"),
            )
            frames.eventsSubscribe -> IncomingBridgeFrame.EventsSubscribe(
                types = obj["types"]?.jsonArray?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
                    ?: emptyList(),
            )
            frames.eventAck -> IncomingBridgeFrame.EventAck(
                id = obj.requireStringField("id"),
            )
            frames.revoke -> IncomingBridgeFrame.Revoke
            frames.serverRemove -> IncomingBridgeFrame.ServerRemove(
                server = obj.stringField("server"),
            )
            else -> IncomingBridgeFrame.Unknown(type = type, raw = obj)
        }
    }

    fun encodePong(frames: FrameNames = ProtocolConstants.frames): String =
        encodeObject(buildJsonObject { put("t", frames.pong) })

    fun encodeHello(
        servers: List<String>,
        platform: String? = null,
        capabilityStatus: Map<String, String>? = null,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.hello)
            put(
                "servers",
                buildJsonArray {
                    servers.forEach { add(JsonPrimitive(it)) }
                },
            )
            if (!platform.isNullOrBlank()) {
                put("platform", platform)
            }
            if (!capabilityStatus.isNullOrEmpty()) {
                put(
                    "capabilityStatus",
                    buildJsonObject {
                        capabilityStatus.forEach { (capability, status) -> put(capability, status) }
                    },
                )
            }
        },
    )

    fun encodeEvent(
        id: String,
        type: String,
        occurredAt: String,
        data: JsonObject,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.event)
            put("id", id)
            put("type", type)
            put("occurred_at", occurredAt)
            put("data", data)
        },
    )

    fun encodeMcpOpened(
        sid: String,
        pod: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.mcpOpened)
            put("sid", sid)
            put("pod", pod)
        },
    )

    fun encodeMcpMsg(
        sid: String,
        pod: String,
        data: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.mcpMsg)
            put("sid", sid)
            put("pod", pod)
            put("data", data)
        },
    )

    fun encodeMcpError(
        sid: String,
        pod: String,
        error: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.mcpError)
            put("sid", sid)
            put("pod", pod)
            put("error", error)
        },
    )

    fun encodeExecStarted(
        sid: String,
        pod: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.execStarted)
            put("sid", sid)
            put("pod", pod)
        },
    )

    fun encodeExecStdout(
        sid: String,
        pod: String,
        data: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.execStdout)
            put("sid", sid)
            put("pod", pod)
            put("data", data)
        },
    )

    fun encodeExecStderr(
        sid: String,
        pod: String,
        data: String,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.execStderr)
            put("sid", sid)
            put("pod", pod)
            put("data", data)
        },
    )

    fun encodeExecExit(
        sid: String,
        pod: String,
        code: Int,
        frames: FrameNames = ProtocolConstants.frames,
    ): String = encodeObject(
        buildJsonObject {
            put("t", frames.execExit)
            put("sid", sid)
            put("pod", pod)
            put("code", code)
        },
    )

    private fun encodeObject(obj: JsonObject): String =
        json.encodeToString(JsonObject.serializer(), obj)

    private fun JsonObject.stringField(key: String): String? =
        (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
            ?: this[key]?.let { runCatching { it.jsonPrimitive.contentOrNull }.getOrNull() }

    private fun JsonObject.requireStringField(key: String): String =
        stringField(key) ?: throw IllegalArgumentException("Missing string field '$key' in bridge frame")
}
