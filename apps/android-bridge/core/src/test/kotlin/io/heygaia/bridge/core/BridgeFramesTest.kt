package io.heygaia.bridge.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

class BridgeFramesTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test
    fun `decodes incoming ping, mcp, exec, revoke and unknown frames`() {
        assertEquals(IncomingBridgeFrame.Ping, BridgeFrameCodec.decodeIncoming("""{"t":"ping"}"""))

        val mcpOpen = BridgeFrameCodec.decodeIncoming(
            """{"t":"mcp.open","sid":"s1","server":"android","pod":"pod-a"}""",
        )
        assertEquals(IncomingBridgeFrame.McpOpen("s1", "android", "pod-a"), mcpOpen)

        val mcpMsg = BridgeFrameCodec.decodeIncoming(
            """{"t":"mcp.msg","sid":"s1","data":"{\"jsonrpc\":\"2.0\"}","pod":"pod-a"}""",
        )
        assertEquals(
            IncomingBridgeFrame.McpMsg("s1", """{"jsonrpc":"2.0"}""", "pod-a"),
            mcpMsg,
        )

        assertEquals(
            IncomingBridgeFrame.McpClose("s1"),
            BridgeFrameCodec.decodeIncoming("""{"t":"mcp.close","sid":"s1"}"""),
        )

        assertEquals(
            IncomingBridgeFrame.ExecOpen("e1", "getprop", "/sdcard", "pod-b"),
            BridgeFrameCodec.decodeIncoming(
                """{"t":"exec.open","sid":"e1","command":"getprop","cwd":"/sdcard","pod":"pod-b"}""",
            ),
        )

        assertEquals(IncomingBridgeFrame.Revoke, BridgeFrameCodec.decodeIncoming("""{"t":"revoke"}"""))
        assertEquals(
            IncomingBridgeFrame.ServerRemove("android"),
            BridgeFrameCodec.decodeIncoming("""{"t":"server.remove","server":"android"}"""),
        )

        val unknown = BridgeFrameCodec.decodeIncoming("""{"t":"future.frame","x":1}""")
        assertIs<IncomingBridgeFrame.Unknown>(unknown)
        assertEquals("future.frame", unknown.type)
    }

    @Test
    fun `rejects mcp open missing required fields`() {
        assertFailsWith<IllegalArgumentException> {
            BridgeFrameCodec.decodeIncoming("""{"t":"mcp.open","sid":"s1"}""")
        }
    }

    @Test
    fun `encodes hello without duplicating platform and echoes pod on up frames`() {
        val hello = json.parseToJsonElement(BridgeFrameCodec.encodeHello(listOf("android"))).jsonObject
        assertEquals("hello", hello["t"]?.jsonPrimitive?.content)
        assertEquals(listOf("android"), hello["servers"]?.jsonArray?.map { it.jsonPrimitive.content })
        assertFalse(hello.containsKey("platform"))

        val opened = json.parseToJsonElement(BridgeFrameCodec.encodeMcpOpened("s1", "pod-1")).jsonObject
        assertEquals("mcp.opened", opened["t"]?.jsonPrimitive?.content)
        assertEquals("s1", opened["sid"]?.jsonPrimitive?.content)
        assertEquals("pod-1", opened["pod"]?.jsonPrimitive?.content)

        val exit = json.parseToJsonElement(BridgeFrameCodec.encodeExecExit("e1", "pod-2", 0)).jsonObject
        assertEquals("exec.exit", exit["t"]?.jsonPrimitive?.content)
        assertEquals(0, exit["code"]?.jsonPrimitive?.int)
    }

    @Test
    fun `decodes events subscribe and event ack frames`() {
        assertEquals(
            IncomingBridgeFrame.EventsSubscribe(listOf("sms.received", "call.incoming")),
            BridgeFrameCodec.decodeIncoming(
                """{"t":"events.subscribe","types":["sms.received","call.incoming"]}""",
            ),
        )
        assertEquals(
            IncomingBridgeFrame.EventsSubscribe(emptyList()),
            BridgeFrameCodec.decodeIncoming("""{"t":"events.subscribe"}"""),
        )
        assertEquals(
            IncomingBridgeFrame.EventAck("evt-1"),
            BridgeFrameCodec.decodeIncoming("""{"t":"event.ack","id":"evt-1"}"""),
        )
    }

    @Test
    fun `encodes event frames with occurred_at and data payload`() {
        val event = json.parseToJsonElement(
            BridgeFrameCodec.encodeEvent(
                id = "evt-1",
                type = "sms.received",
                occurredAt = "2026-12-03T10:00:00Z",
                data = buildJsonObject {
                    put("sender", "+15551234567")
                    put("body", "hello")
                },
            ),
        ).jsonObject

        assertEquals("event", event["t"]?.jsonPrimitive?.content)
        assertEquals("evt-1", event["id"]?.jsonPrimitive?.content)
        assertEquals("sms.received", event["type"]?.jsonPrimitive?.content)
        assertEquals("2026-12-03T10:00:00Z", event["occurred_at"]?.jsonPrimitive?.content)
        assertEquals("+15551234567", event["data"]?.jsonObject?.get("sender")?.jsonPrimitive?.content)
    }

    @Test
    fun `encodes platform and capability status in hello when provided`() {
        val hello = json.parseToJsonElement(
            BridgeFrameCodec.encodeHello(
                servers = listOf("android"),
                platform = "android",
                capabilityStatus = mapOf("screen" to "granted", "sms" to "denied"),
            ),
        ).jsonObject

        assertEquals("android", hello["platform"]?.jsonPrimitive?.content)
        val status = hello["capabilityStatus"]?.jsonObject
        assertEquals("granted", status?.get("screen")?.jsonPrimitive?.content)
        assertEquals("denied", status?.get("sms")?.jsonPrimitive?.content)
    }
}
