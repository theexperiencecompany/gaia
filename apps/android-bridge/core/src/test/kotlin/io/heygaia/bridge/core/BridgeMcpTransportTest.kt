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
import kotlin.test.assertTrue
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

class BridgeMcpTransportTest {
    private val json = Json { ignoreUnknownKeys = true }

    private fun testMcpServer(): Server {
        val server = Server(
            serverInfo = Implementation(name = "gaia-android-bridge-test", version = "0.1.0"),
            options = ServerOptions(
                capabilities = ServerCapabilities(
                    tools = ServerCapabilities.Tools(listChanged = false),
                ),
            ),
        )
        server.addTool(
            name = "device_echo",
            description = "Echo input message from the test device",
            inputSchema = ToolSchema(
                properties = buildJsonObject {
                    put(
                        "text",
                        buildJsonObject {
                            put("type", "string")
                        },
                    )
                },
                required = listOf("text"),
            ),
        ) { request ->
            val arg = (request.arguments?.get("text") as? JsonPrimitive)?.content ?: ""
            CallToolResult(content = listOf(TextContent(text = "echo:$arg")))
        }
        return server
    }

    @Test
    fun `runs initialize, tools list, and tool call through official Kotlin MCP SDK over bridge frames`() = runTest {
        val host = BridgeMcpSessionHost(mapOf("android" to testMcpServer()))
        val sentFrames = Channel<String>(Channel.UNLIMITED)
        val sendFrame: suspend (String) -> Unit = { sentFrames.send(it) }

        host.openSession(sid = "sid-1", serverKey = "android", pod = "pod-x", sendFrame = sendFrame)
        val opened = json.parseToJsonElement(withTimeout(5_000) { sentFrames.receive() }).jsonObject
        assertEquals("mcp.opened", opened["t"]?.jsonPrimitive?.content)
        assertEquals("sid-1", opened["sid"]?.jsonPrimitive?.content)
        assertEquals("pod-x", opened["pod"]?.jsonPrimitive?.content)

        // 1. initialize
        host.handleMessage(
            sid = "sid-1",
            rawJsonRpc = """{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"gaia-cloud","version":"1.0"}}}""",
            pod = "pod-x",
            sendFrame = sendFrame,
        )
        val initMsg = receiveMcpMsgPayload(sentFrames, expectedId = 1, expectedPod = "pod-x")
        assertEquals(
            "gaia-android-bridge-test",
            initMsg["result"]?.jsonObject?.get("serverInfo")?.jsonObject?.get("name")?.jsonPrimitive?.content,
        )

        // 2. notifications/initialized
        host.handleMessage(
            sid = "sid-1",
            rawJsonRpc = """{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}""",
            pod = "pod-x",
            sendFrame = sendFrame,
        )

        // 3. tools/list
        host.handleMessage(
            sid = "sid-1",
            rawJsonRpc = """{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}""",
            pod = "pod-x",
            sendFrame = sendFrame,
        )
        val listMsg = receiveMcpMsgPayload(sentFrames, expectedId = 2, expectedPod = "pod-x")
        val tools = listMsg["result"]?.jsonObject?.get("tools")?.jsonArray.orEmpty()
        assertEquals(listOf("device_echo"), tools.map { it.jsonObject["name"]?.jsonPrimitive?.content })

        // 4. tools/call
        host.handleMessage(
            sid = "sid-1",
            rawJsonRpc = """{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"device_echo","arguments":{"text":"moto"}}}""",
            pod = "pod-x",
            sendFrame = sendFrame,
        )
        val callMsg = receiveMcpMsgPayload(sentFrames, expectedId = 3, expectedPod = "pod-x")
        val contentText = callMsg["result"]?.jsonObject
            ?.get("content")?.jsonArray?.firstOrNull()
            ?.jsonObject?.get("text")?.jsonPrimitive?.content
        assertEquals("echo:moto", contentText)

        // 5. close session
        host.closeSession("sid-1")
        assertEquals(0, host.activeSessionCount)
    }

    @Test
    fun `emits mcp error when opening unconfigured server`() = runTest {
        val host = BridgeMcpSessionHost(emptyMap())
        val sentFrames = Channel<String>(Channel.UNLIMITED)

        host.openSession(sid = "sid-bad", serverKey = "missing", pod = "pod-y") {
            sentFrames.send(it)
        }

        val errObj = json.parseToJsonElement(withTimeout(5_000) { sentFrames.receive() }).jsonObject
        assertEquals("mcp.error", errObj["t"]?.jsonPrimitive?.content)
        assertEquals("sid-bad", errObj["sid"]?.jsonPrimitive?.content)
        assertEquals("pod-y", errObj["pod"]?.jsonPrimitive?.content)
        assertTrue(errObj["error"]?.jsonPrimitive?.content.orEmpty().contains("missing"))
    }

    private suspend fun receiveMcpMsgPayload(
        sentFrames: Channel<String>,
        expectedId: Int,
        expectedPod: String,
    ): JsonObject {
        val frame = json.parseToJsonElement(withTimeout(5_000) { sentFrames.receive() }).jsonObject
        assertEquals("mcp.msg", frame["t"]?.jsonPrimitive?.content)
        assertEquals(expectedPod, frame["pod"]?.jsonPrimitive?.content)
        val payload = json.parseToJsonElement(frame["data"]!!.jsonPrimitive.content).jsonObject
        assertEquals(expectedId, payload["id"]?.jsonPrimitive?.int)
        return payload
    }
}
