package io.heygaia.bridge.core

import io.modelcontextprotocol.kotlin.sdk.server.Server
import io.modelcontextprotocol.kotlin.sdk.server.ServerOptions
import io.modelcontextprotocol.kotlin.sdk.types.CallToolResult
import io.modelcontextprotocol.kotlin.sdk.types.Implementation
import io.modelcontextprotocol.kotlin.sdk.types.ServerCapabilities
import io.modelcontextprotocol.kotlin.sdk.types.TextContent
import io.modelcontextprotocol.kotlin.sdk.types.ToolSchema
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer

class BridgeTunnelClientTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test
    fun `handles hello, ping-pong, MCP call, capped exec, and revoke over WebSocket`() = runBlocking {
        val server = Server(
            serverInfo = Implementation(name = "gaia-android", version = "0.1.0"),
            options = ServerOptions(
                capabilities = ServerCapabilities(
                    tools = ServerCapabilities.Tools(listChanged = false),
                ),
            ),
        )
        server.addTool(
            name = "battery_ping",
            description = "Return static level",
            inputSchema = ToolSchema(),
        ) {
            CallToolResult(content = listOf(TextContent(text = "87%")))
        }

        val capturedAuth = CompletableDeferred<String?>()
        val seenFrames = mutableListOf<String>()
        val conversationDone = CompletableDeferred<Unit>()

        MockWebServer().use { mockServer ->
            mockServer.enqueue(
                MockResponse().withWebSocketUpgrade(
                    object : WebSocketListener() {
                        override fun onOpen(webSocket: WebSocket, response: Response) {
                            capturedAuth.complete(response.request.header("Authorization"))
                        }

                        override fun onMessage(webSocket: WebSocket, text: String) {
                            seenFrames.add(text)
                            val obj = json.parseToJsonElement(text).jsonObject
                            when (obj["t"]?.jsonPrimitive?.content) {
                                "hello" -> {
                                    webSocket.send("""{"t":"ping"}""")
                                    webSocket.send("""{"t":"mcp.open","sid":"s1","server":"android","pod":"pod-ws"}""")
                                }
                                "mcp.opened" -> {
                                    webSocket.send(
                                        """{"t":"mcp.msg","sid":"s1","pod":"pod-ws","data":"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"cloud\",\"version\":\"1.0\"}}}"}""",
                                    )
                                }
                                "mcp.msg" -> {
                                    val rpc = json.parseToJsonElement(obj["data"]!!.jsonPrimitive.content).jsonObject
                                    if (rpc["id"]?.jsonPrimitive?.int == 1) {
                                        webSocket.send(
                                            """{"t":"mcp.msg","sid":"s1","pod":"pod-ws","data":"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\",\"params\":{}}"}""",
                                        )
                                        webSocket.send(
                                            """{"t":"mcp.msg","sid":"s1","pod":"pod-ws","data":"{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"battery_ping\",\"arguments\":{}}}"}""",
                                        )
                                    } else if (rpc["id"]?.jsonPrimitive?.int == 2) {
                                        webSocket.send(
                                            """{"t":"exec.open","sid":"e1","command":"echo big","pod":"pod-ws"}""",
                                        )
                                    }
                                }
                                "exec.exit" -> {
                                    webSocket.send("""{"t":"revoke"}""")
                                    conversationDone.complete(Unit)
                                }
                            }
                        }

                        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                            webSocket.close(code, reason)
                        }
                    },
                ),
            )

            val wsUrl = mockServer.url("/api/v1/ws/device").toString()
                .replaceFirst("http://", "ws://")
            val okHttp = OkHttpClient()
            var revokedCalled = false
            val tunnel = BridgeTunnelClient(
                wsUrl = wsUrl,
                mcpHost = BridgeMcpSessionHost(mapOf("android" to server)),
                httpClient = okHttp,
                execHandler = ExecHandler { _, _, emit ->
                    emit(ExecStreamEvent(stdout = "1234567890"))
                    emit(ExecStreamEvent(stderr = "err"))
                    0
                },
                maxExecOutputBytes = 6,
                onRevoked = { revokedCalled = true },
            )

            try {
                val outcome = withTimeout(10_000) {
                    tunnel.connectAndServe("jwt-device-token")
                }
                withTimeout(5_000) { conversationDone.await() }

                assertEquals(BridgeTunnelClient.DisconnectOutcome.Revoked, outcome)
                assertEquals("Bearer jwt-device-token", capturedAuth.await())

                val parsed = seenFrames.map { json.parseToJsonElement(it).jsonObject }
                val hello = parsed.first { it["t"]?.jsonPrimitive?.content == "hello" }
                assertNull(hello["platform"])
                assertEquals(1, parsed.count { it["t"]?.jsonPrimitive?.content == "pong" })

                val stdoutChunks = parsed
                    .filter { it["t"]?.jsonPrimitive?.content == "exec.stdout" }
                    .joinToString("") { it["data"]!!.jsonPrimitive.content }
                assertEquals("123456", stdoutChunks)
                assertEquals(0, parsed.count { it["t"]?.jsonPrimitive?.content == "exec.stderr" })

                val toolCallMsg = parsed.last { it["t"]?.jsonPrimitive?.content == "mcp.msg" }
                val rpcResult = json.parseToJsonElement(toolCallMsg["data"]!!.jsonPrimitive.content).jsonObject
                assertEquals(
                    "87%",
                    rpcResult["result"]?.jsonObject?.get("content")?.jsonArray?.first()
                        ?.jsonObject?.get("text")?.jsonPrimitive?.content,
                )
                assertEquals(false, revokedCalled) // onRevoked runs in runReconnectLoop
            } finally {
                okHttp.dispatcher.executorService.shutdown()
                okHttp.connectionPool.evictAll()
            }
        }
    }

    @Test
    fun `invokes onRevoked and stops reconnect loop on 401 token refresh rejection`() = runBlocking {
        var revoked = false
        val tunnel = BridgeTunnelClient(
            wsUrl = "ws://127.0.0.1:1/api/v1/ws/device",
            mcpHost = BridgeMcpSessionHost(emptyMap()),
            onRevoked = { revoked = true },
        )

        tunnel.runReconnectLoop(
            refreshCredential = { throw DeviceCredentialRejectedException(401, "revoked") },
            scope = this,
        )

        assertEquals(true, revoked)
        assertEquals(TunnelState.Revoked, tunnel.state.value)
    }

    @Test
    fun `emits exec error exit 127 when execHandler is absent and triggers onServerRemove`() = runBlocking {
        val removedServer = CompletableDeferred<String?>()
        val seenFrames = mutableListOf<String>()
        val conversationDone = CompletableDeferred<Unit>()
        val okHttp = OkHttpClient()

        MockWebServer().use { mockServer ->
            mockServer.enqueue(
                MockResponse().withWebSocketUpgrade(
                    object : WebSocketListener() {
                        override fun onMessage(webSocket: WebSocket, text: String) {
                            seenFrames.add(text)
                            val obj = json.parseToJsonElement(text).jsonObject
                            when (obj["t"]?.jsonPrimitive?.content) {
                                "hello" -> {
                                    webSocket.send("""{"t":"server.remove","server":"android"}""")
                                    webSocket.send("""{"t":"exec.open","sid":"e2","command":"ls","pod":"pod-z"}""")
                                }
                                "exec.exit" -> {
                                    webSocket.send("""{"t":"revoke"}""")
                                    conversationDone.complete(Unit)
                                }
                            }
                        }

                        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                            webSocket.close(code, reason)
                        }
                    },
                ),
            )

            val wsUrl = mockServer.url("/api/v1/ws/device").toString()
                .replaceFirst("http://", "ws://")
            val tunnel = BridgeTunnelClient(
                wsUrl = wsUrl,
                mcpHost = BridgeMcpSessionHost(emptyMap()),
                httpClient = okHttp,
                execHandler = null,
                onServerRemove = { removedServer.complete(it) },
            )

            try {
                val outcome = withTimeout(10_000) {
                    tunnel.connectAndServe("jwt-token")
                }
                withTimeout(5_000) { conversationDone.await() }
                assertEquals(BridgeTunnelClient.DisconnectOutcome.Revoked, outcome)
                assertEquals("android", withTimeout(5_000) { removedServer.await() })

                val exitFrame = seenFrames
                    .map { json.parseToJsonElement(it).jsonObject }
                    .first { it["t"]?.jsonPrimitive?.content == "exec.exit" }
                assertEquals(127, exitFrame["code"]?.jsonPrimitive?.int)
                assertEquals("pod-z", exitFrame["pod"]?.jsonPrimitive?.content)
            } finally {
                okHttp.dispatcher.executorService.shutdown()
                okHttp.connectionPool.evictAll()
            }
        }
    }

    @Test
    fun `routes events subscribe and ack and sends events over the live socket`() = runBlocking {
        val subscribed = CompletableDeferred<List<String>>()
        val acked = CompletableDeferred<String>()
        val receivedEvents = mutableListOf<JsonObject>()
        val okHttp = OkHttpClient()

        MockWebServer().use { mockServer ->
            mockServer.enqueue(
                MockResponse().withWebSocketUpgrade(
                    object : WebSocketListener() {
                        override fun onMessage(webSocket: WebSocket, text: String) {
                            val obj = json.parseToJsonElement(text).jsonObject
                            when (obj["t"]?.jsonPrimitive?.content) {
                                "hello" -> webSocket.send(
                                    """{"t":"events.subscribe","types":["sms.received","call.incoming"]}""",
                                )
                                "event" -> {
                                    receivedEvents.add(obj)
                                    val id = obj["id"]?.jsonPrimitive?.content.orEmpty()
                                    webSocket.send("""{"t":"event.ack","id":"$id"}""")
                                    webSocket.send("""{"t":"revoke"}""")
                                }
                            }
                        }

                        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                            webSocket.close(code, reason)
                        }
                    },
                ),
            )

            val wsUrl = mockServer.url("/api/v1/ws/device").toString()
                .replaceFirst("http://", "ws://")
            val tunnel = BridgeTunnelClient(
                wsUrl = wsUrl,
                mcpHost = BridgeMcpSessionHost(emptyMap()),
                httpClient = okHttp,
                onEventsSubscribe = { subscribed.complete(it) },
                onEventAck = { acked.complete(it) },
            )

            try {
                assertFalse(
                    tunnel.sendEvent("evt-pre", "sms.received", "2026-12-03T00:00:00Z", JsonObject(emptyMap())),
                )

                val outcomeDeferred = async { tunnel.connectAndServe("jwt-events") }

                assertEquals(
                    listOf("sms.received", "call.incoming"),
                    withTimeout(5_000) { subscribed.await() },
                )

                val sent = tunnel.sendEvent(
                    id = "evt-1",
                    type = "sms.received",
                    occurredAt = "2026-12-03T10:00:00Z",
                    data = buildJsonObject {
                        put("sender", "+15551234567")
                        put("body", "hello")
                    },
                )
                assertTrue(sent)

                assertEquals("evt-1", withTimeout(5_000) { acked.await() })
                assertEquals(
                    BridgeTunnelClient.DisconnectOutcome.Revoked,
                    withTimeout(10_000) { outcomeDeferred.await() },
                )

                val event = receivedEvents.single()
                assertEquals("event", event["t"]?.jsonPrimitive?.content)
                assertEquals("sms.received", event["type"]?.jsonPrimitive?.content)
                assertEquals("2026-12-03T10:00:00Z", event["occurred_at"]?.jsonPrimitive?.content)
                assertEquals(
                    "+15551234567",
                    event["data"]?.jsonObject?.get("sender")?.jsonPrimitive?.content,
                )
            } finally {
                okHttp.dispatcher.executorService.shutdown()
                okHttp.connectionPool.evictAll()
            }
        }
    }

    @Test
    fun `announces platform and capability status in hello`() = runBlocking {
        val helloSeen = CompletableDeferred<JsonObject>()
        val okHttp = OkHttpClient()

        MockWebServer().use { mockServer ->
            mockServer.enqueue(
                MockResponse().withWebSocketUpgrade(
                    object : WebSocketListener() {
                        override fun onMessage(webSocket: WebSocket, text: String) {
                            val obj = json.parseToJsonElement(text).jsonObject
                            if (obj["t"]?.jsonPrimitive?.content == "hello") {
                                helloSeen.complete(obj)
                                webSocket.send("""{"t":"revoke"}""")
                            }
                        }

                        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                            webSocket.close(code, reason)
                        }
                    },
                ),
            )

            val wsUrl = mockServer.url("/api/v1/ws/device").toString()
                .replaceFirst("http://", "ws://")
            val tunnel = BridgeTunnelClient(
                wsUrl = wsUrl,
                mcpHost = BridgeMcpSessionHost(emptyMap()),
                httpClient = okHttp,
                platform = "android",
                capabilityStatusProvider = { mapOf("screen" to "granted") },
            )

            try {
                val outcome = withTimeout(10_000) { tunnel.connectAndServe("jwt-platform") }
                val hello = withTimeout(5_000) { helloSeen.await() }

                assertEquals("android", hello["platform"]?.jsonPrimitive?.content)
                assertEquals(
                    "granted",
                    hello["capabilityStatus"]?.jsonObject?.get("screen")?.jsonPrimitive?.content,
                )
                assertEquals(BridgeTunnelClient.DisconnectOutcome.Revoked, outcome)
            } finally {
                okHttp.dispatcher.executorService.shutdown()
                okHttp.connectionPool.evictAll()
            }
        }
    }
}
