package io.heygaia.bridge.core

import io.modelcontextprotocol.kotlin.sdk.server.Server
import io.modelcontextprotocol.kotlin.sdk.server.ServerSession
import io.modelcontextprotocol.kotlin.sdk.shared.AbstractTransport
import io.modelcontextprotocol.kotlin.sdk.shared.TransportSendOptions
import io.modelcontextprotocol.kotlin.sdk.types.JSONRPCMessage
import io.modelcontextprotocol.kotlin.sdk.types.McpJson
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Custom MCP [io.modelcontextprotocol.kotlin.sdk.shared.Transport] that pumps
 * JSON-RPC messages over GAIA's `mcp.msg` bridge frames for one tunnel session.
 */
class BridgeMcpTransport(
    val sid: String,
    val pod: String,
    private val sendJsonRpc: suspend (sid: String, pod: String, rawJsonRpc: String) -> Unit,
) : AbstractTransport() {
    private val started = AtomicBoolean(false)
    private val closed = AtomicBoolean(false)

    override suspend fun start() {
        started.set(true)
    }

    override suspend fun send(
        message: JSONRPCMessage,
        options: TransportSendOptions?,
    ) {
        check(!closed.get()) { "Cannot send on closed BridgeMcpTransport (sid=$sid)" }
        val encoded = McpJson.encodeToString(JSONRPCMessage.serializer(), message)
        sendJsonRpc(sid, pod, encoded)
    }

    suspend fun deliverIncomingJsonRpc(rawJsonRpc: String) {
        if (closed.get()) return
        val message = try {
            McpJson.decodeFromString(JSONRPCMessage.serializer(), rawJsonRpc)
        } catch (err: Throwable) {
            invokeOnErrorCallback(err)
            throw err
        }
        _onMessage(message)
    }

    override suspend fun close() {
        if (closed.compareAndSet(false, true)) {
            invokeOnCloseCallback()
        }
    }
}

/**
 * Hosts named in-process MCP [Server]s behind the device tunnel multiplexer.
 * Each `mcp.open` frame allocates an isolated [ServerSession] bound to a [BridgeMcpTransport].
 */
class BridgeMcpSessionHost(
    private val servers: Map<String, Server>,
) {
    private data class ActiveSession(
        val transport: BridgeMcpTransport,
        val session: ServerSession,
    )

    private val sessions = ConcurrentHashMap<String, ActiveSession>()

    val exposedServerKeys: List<String>
        get() = servers.keys.sorted()

    val activeSessionCount: Int
        get() = sessions.size

    suspend fun openSession(
        sid: String,
        serverKey: String,
        pod: String,
        sendFrame: suspend (String) -> Unit,
    ) {
        val server = servers[serverKey]
        if (server == null) {
            sendFrame(
                BridgeFrameCodec.encodeMcpError(
                    sid = sid,
                    pod = pod,
                    error = "Local server '$serverKey' is not configured",
                ),
            )
            return
        }

        // Replace any stale session sharing this sid before opening the new one.
        closeSession(sid)

        val transport = BridgeMcpTransport(sid = sid, pod = pod) { sessionId, targetPod, rawJsonRpc ->
            sendFrame(
                BridgeFrameCodec.encodeMcpMsg(
                    sid = sessionId,
                    pod = targetPod,
                    data = rawJsonRpc,
                ),
            )
        }
        try {
            val session = server.createSession(transport)
            val active = ActiveSession(transport = transport, session = session)
            sessions[sid] = active
            transport.onClose {
                sessions.remove(sid, active)
            }
            sendFrame(BridgeFrameCodec.encodeMcpOpened(sid = sid, pod = pod))
        } catch (err: Throwable) {
            runCatching { transport.close() }
            sendFrame(
                BridgeFrameCodec.encodeMcpError(
                    sid = sid,
                    pod = pod,
                    error = err.message ?: "Failed to open MCP server '$serverKey'",
                ),
            )
        }
    }

    suspend fun handleMessage(
        sid: String,
        rawJsonRpc: String,
        pod: String?,
        sendFrame: suspend (String) -> Unit,
    ) {
        val active = sessions[sid]
        if (active == null) {
            if (pod != null) {
                sendFrame(
                    BridgeFrameCodec.encodeMcpError(
                        sid = sid,
                        pod = pod,
                        error = "No active MCP session '$sid'",
                    ),
                )
            }
            return
        }
        active.transport.deliverIncomingJsonRpc(rawJsonRpc)
    }

    suspend fun closeSession(sid: String) {
        val active = sessions.remove(sid) ?: return
        runCatching { active.session.close() }
        runCatching { active.transport.close() }
    }

    suspend fun closeAll() {
        val sids = sessions.keys.toList()
        for (sid in sids) {
            closeSession(sid)
        }
    }
}
