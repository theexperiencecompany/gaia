package io.heygaia.bridge.core

import io.modelcontextprotocol.kotlin.sdk.types.CallToolResult
import io.modelcontextprotocol.kotlin.sdk.types.TextContent
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

class ToolDispatcherTest {
    private val catalog = DeviceCapabilities.catalog

    private fun CallToolResult.firstText(): String =
        content.orEmpty().filterIsInstance<TextContent>().firstOrNull()?.text.orEmpty()

    private fun textResult(text: String): CallToolResult =
        CallToolResult(content = listOf(TextContent(text = text)))

    @Test
    fun `registering an unknown tool fails loudly`() {
        val registry = AndroidToolRegistry(catalog)
        assertFailsWith<IllegalArgumentException> {
            registry.register("not_a_real_tool") { textResult("nope") }
        }
    }

    @Test
    fun `missing required arguments are rejected before the handler runs`() = runTest {
        val audits = InMemoryAuditLogStore()
        val registry = AndroidToolRegistry(catalog, audits)
        var invoked = false
        registry.register("input_tap") {
            invoked = true
            textResult("tapped")
        }

        val result = registry.dispatch("input_tap", buildJsonObject { put("x", 1) })

        assertEquals(true, result.isError)
        assertFalse(invoked)
        assertTrue(result.firstText().contains("y"))
        assertEquals("invalid_args", audits.listRecent().single().outcome)
    }

    @Test
    fun `arguments are validated against basic scalar json types`() = runTest {
        val registry = AndroidToolRegistry(catalog)
        var invoked = false
        registry.register("input_tap") {
            invoked = true
            textResult("tapped")
        }

        val result = registry.dispatch(
            "input_tap",
            buildJsonObject {
                put("x", "not-a-number")
                put("y", 2)
            },
        )

        assertEquals(true, result.isError)
        assertFalse(invoked)
        assertTrue(result.firstText().contains("x"))
        assertTrue(result.firstText().contains("number"))
    }

    @Test
    fun `dispatches a valid call, returns the handler result and audits ok`() = runTest {
        val audits = InMemoryAuditLogStore()
        val registry = AndroidToolRegistry(catalog, audits)
        registry.register("system_battery") { textResult("100%") }

        val result = registry.dispatch("system_battery", JsonObject(emptyMap()))

        assertFalse(result.isError == true)
        assertEquals("100%", result.firstText())

        val audit = audits.listRecent().single()
        assertEquals(AuditKind.TOOL, audit.kind)
        assertEquals("system_battery", audit.capability)
        assertEquals("ok", audit.outcome)
    }

    @Test
    fun `capability unavailable becomes an error result and is audited`() = runTest {
        val audits = InMemoryAuditLogStore()
        val registry = AndroidToolRegistry(catalog, audits)
        registry.register("screen_capture") {
            throw CapabilityUnavailableException(
                capability = "screen",
                setupHint = "Turn on Accessibility for GAIA Bridge",
            )
        }

        val result = registry.dispatch("screen_capture", JsonObject(emptyMap()))

        assertEquals(true, result.isError)
        assertEquals(
            "capability_unavailable: Turn on Accessibility for GAIA Bridge",
            result.firstText(),
        )
        assertEquals("capability_unavailable", audits.listRecent().single().outcome)
    }

    @Test
    fun `registers handlers for a tool without exposing them for unknown names`() = runTest {
        val registry = AndroidToolRegistry(catalog)
        registry.register("clipboard_read") { textResult("clip") }

        assertEquals(setOf("clipboard_read"), registry.registeredToolNames())
        assertFailsWith<IllegalArgumentException> {
            registry.register("clipboard_read") { textResult("duplicate") }
        }
    }

    @Test
    fun `builds an mcp server exposing every catalog tool under the android key`() {
        val registry = AndroidToolRegistry(catalog)

        val server = registry.buildServer()

        assertEquals("android", AndroidToolRegistry.SERVER_KEY)
        assertEquals(catalog.tools.size, server.tools.size)
        assertTrue(server.tools.containsKey("input_tap"))
        assertTrue(server.tools.containsKey("system_battery"))
    }
}
