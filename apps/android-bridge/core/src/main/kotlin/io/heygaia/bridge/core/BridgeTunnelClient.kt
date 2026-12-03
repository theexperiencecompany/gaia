package io.heygaia.bridge.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

sealed interface TunnelState {
    data object Disconnected : TunnelState
    data object Connecting : TunnelState
    data object Connected : TunnelState
    data class BackingOff(val delayMs: Long, val attempt: Int) : TunnelState
    data object Revoked : TunnelState
}

data class ExecStreamEvent(
    val stdout: String? = null,
    val stderr: String? = null,
    val exitCode: Int? = null,
)

fun interface ExecHandler {
    suspend fun execute(
        command: String,
        cwd: String?,
        emit: suspend (ExecStreamEvent) -> Unit,
    ): Int
}

class BridgeTunnelClient(
    private val wsUrl: String,
    private val mcpHost: BridgeMcpSessionHost,
    private val httpClient: OkHttpClient = OkHttpClient(),
    private val backoff: ReconnectBackoff = ReconnectBackoff(),
    private val execHandler: ExecHandler? = null,
    private val maxExecOutputBytes: Int = ProtocolConstants.exec.maxOutputBytes,
    private val onRevoked: suspend () -> Unit = {},
    private val onServerRemove: suspend (String?) -> Unit = {},
    private val platform: String? = null,
    private val capabilityStatusProvider: () -> Map<String, String> = { emptyMap() },
    private val onEventsSubscribe: suspend (List<String>) -> Unit = {},
    private val onEventAck: suspend (String) -> Unit = {},
) {
    private val mutableState = MutableStateFlow<TunnelState>(TunnelState.Disconnected)
    val state: StateFlow<TunnelState> = mutableState.asStateFlow()

    @Volatile
    private var activeSocket: WebSocket? = null

    suspend fun runReconnectLoop(
        refreshCredential: suspend () -> String,
        scope: CoroutineScope,
    ) {
        var attempt = 0
        while (scope.isActive) {
            val accessToken = try {
                mutableState.value = TunnelState.Connecting
                refreshCredential()
            } catch (_: DeviceCredentialRejectedException) {
                mutableState.value = TunnelState.Revoked
                onRevoked()
                return
            } catch (err: Throwable) {
                val delayMs = backoff.nextDelayMs(attempt++)
                mutableState.value = TunnelState.BackingOff(delayMs = delayMs, attempt = attempt)
                delay(delayMs)
                continue
            }

            val outcome = connectAndServe(accessToken)
            when (outcome) {
                DisconnectOutcome.Revoked -> {
                    mutableState.value = TunnelState.Revoked
                    onRevoked()
                    return
                }
                DisconnectOutcome.Cancelled -> {
                    mutableState.value = TunnelState.Disconnected
                    return
                }
                is DisconnectOutcome.Retry -> {
                    if (outcome.wasHealthy) {
                        attempt = 0
                    }
                    val delayMs = backoff.nextDelayMs(attempt++)
                    mutableState.value = TunnelState.BackingOff(delayMs = delayMs, attempt = attempt)
                    delay(delayMs)
                }
            }
        }
    }

    suspend fun connectAndServe(accessToken: String): DisconnectOutcome {
        mutableState.value = TunnelState.Connecting
        val inbound = Channel<String>(Channel.UNLIMITED)
        val terminated = CompletableDeferred<DisconnectOutcome>()
        val connectionScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

        val request = Request.Builder()
            .url(wsUrl)
            .header("Authorization", "Bearer $accessToken")
            .build()

        var opened = false
        val listener = object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                opened = true
                activeSocket = webSocket
                mutableState.value = TunnelState.Connected
                webSocket.send(
                    BridgeFrameCodec.encodeHello(
                        servers = mcpHost.exposedServerKeys,
                        platform = platform,
                        capabilityStatus = capabilityStatusProvider().ifEmpty { null },
                    ),
                )
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                inbound.trySend(text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, reason)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (activeSocket === webSocket) activeSocket = null
                inbound.close()
                val outcome = if (code == WS_POLICY_VIOLATION_CODE && reason == DEVICE_REVOKED_REASON) {
                    DisconnectOutcome.Revoked
                } else {
                    DisconnectOutcome.Retry(wasHealthy = opened)
                }
                terminated.complete(outcome)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (activeSocket === webSocket) activeSocket = null
                inbound.close()
                terminated.complete(DisconnectOutcome.Retry(wasHealthy = opened))
            }
        }

        val ws = httpClient.newWebSocket(request, listener)
        val readerJob: Job = connectionScope.launch {
            val sendFrame: suspend (String) -> Unit = { frameText ->
                ws.send(frameText)
            }
            for (raw in inbound) {
                handleFrame(raw = raw, sendFrame = sendFrame, ws = ws, terminated = terminated)
            }
        }

        return try {
            terminated.await()
        } catch (err: kotlinx.coroutines.CancellationException) {
            terminated.complete(DisconnectOutcome.Cancelled)
            ws.close(1000, "client shutdown")
            throw err
        } finally {
            readerJob.cancel()
            mcpHost.closeAll()
            connectionScope.cancel()
            if (activeSocket === ws) activeSocket = null
            if (mutableState.value !is TunnelState.Revoked) {
                mutableState.value = TunnelState.Disconnected
            }
        }
    }

    /**
     * Sends one event frame over the live socket. Returns `false` when the
     * tunnel is not connected so callers can leave the event queued for the
     * next flush.
     */
    fun sendEvent(id: String, type: String, occurredAt: String, data: JsonObject): Boolean {
        val socket = activeSocket ?: return false
        return socket.send(BridgeFrameCodec.encodeEvent(id, type, occurredAt, data))
    }

    private suspend fun handleFrame(
        raw: String,
        sendFrame: suspend (String) -> Unit,
        ws: WebSocket,
        terminated: CompletableDeferred<DisconnectOutcome>,
    ) {
        val frame = runCatching { BridgeFrameCodec.decodeIncoming(raw) }.getOrNull() ?: return
        when (frame) {
            IncomingBridgeFrame.Ping -> sendFrame(BridgeFrameCodec.encodePong())
            is IncomingBridgeFrame.McpOpen -> mcpHost.openSession(
                sid = frame.sid,
                serverKey = frame.server,
                pod = frame.pod,
                sendFrame = sendFrame,
            )
            is IncomingBridgeFrame.McpClose -> mcpHost.closeSession(frame.sid)
            is IncomingBridgeFrame.McpMsg -> mcpHost.handleMessage(
                sid = frame.sid,
                rawJsonRpc = frame.data,
                pod = frame.pod,
                sendFrame = sendFrame,
            )
            is IncomingBridgeFrame.ExecOpen -> handleExecOpen(frame, sendFrame)
            is IncomingBridgeFrame.EventsSubscribe -> onEventsSubscribe(frame.types)
            is IncomingBridgeFrame.EventAck -> onEventAck(frame.id)
            IncomingBridgeFrame.Revoke -> {
                ws.close(1000, "revoked")
                terminated.complete(DisconnectOutcome.Revoked)
            }
            is IncomingBridgeFrame.ServerRemove -> onServerRemove(frame.server)
            is IncomingBridgeFrame.Unknown -> Unit
        }
    }

    private suspend fun handleExecOpen(
        frame: IncomingBridgeFrame.ExecOpen,
        sendFrame: suspend (String) -> Unit,
    ) {
        val handler = execHandler
        if (handler == null) {
            sendFrame(
                BridgeFrameCodec.encodeExecStderr(
                    sid = frame.sid,
                    pod = frame.pod,
                    data = "Shell execution is not available on this device.",
                ),
            )
            sendFrame(BridgeFrameCodec.encodeExecExit(sid = frame.sid, pod = frame.pod, code = 127))
            return
        }

        sendFrame(BridgeFrameCodec.encodeExecStarted(sid = frame.sid, pod = frame.pod))
        var bytesUsed = 0
        val emit: suspend (ExecStreamEvent) -> Unit = { event ->
            event.stdout?.let { chunk ->
                val bounded = takeWithinCap(chunk, maxExecOutputBytes - bytesUsed)
                if (bounded.isNotEmpty()) {
                    bytesUsed += bounded.length
                    sendFrame(BridgeFrameCodec.encodeExecStdout(frame.sid, frame.pod, bounded))
                }
            }
            event.stderr?.let { chunk ->
                val bounded = takeWithinCap(chunk, maxExecOutputBytes - bytesUsed)
                if (bounded.isNotEmpty()) {
                    bytesUsed += bounded.length
                    sendFrame(BridgeFrameCodec.encodeExecStderr(frame.sid, frame.pod, bounded))
                }
            }
        }

        val exitCode = try {
            handler.execute(frame.command, frame.cwd, emit)
        } catch (err: Throwable) {
            emit(ExecStreamEvent(stderr = err.message ?: "exec failed"))
            1
        }
        sendFrame(BridgeFrameCodec.encodeExecExit(sid = frame.sid, pod = frame.pod, code = exitCode))
    }

    private fun takeWithinCap(chunk: String, remaining: Int): String =
        if (remaining <= 0) "" else if (chunk.length <= remaining) chunk else chunk.substring(0, remaining)

    sealed interface DisconnectOutcome {
        data object Revoked : DisconnectOutcome
        data object Cancelled : DisconnectOutcome
        data class Retry(val wasHealthy: Boolean) : DisconnectOutcome
    }

    companion object {
        private const val WS_POLICY_VIOLATION_CODE = 1008
        private const val DEVICE_REVOKED_REASON = "device revoked"
    }
}
