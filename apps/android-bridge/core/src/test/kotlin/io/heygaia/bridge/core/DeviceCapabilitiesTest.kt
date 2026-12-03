package io.heygaia.bridge.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive

class DeviceCapabilitiesTest {
    private val catalog = DeviceCapabilities.catalog

    @Test
    fun `loads the generated catalog with tools, specials and events`() {
        assertEquals("android", catalog.serverKey)
        assertEquals(catalog.tools.size, catalog.toolsByName.size)
        assertTrue(catalog.tools.any { it.name == "input_tap" })
        assertTrue(catalog.special.any { it.name == "shell" })

        val sms = catalog.eventsByType.getValue("sms.received")
        assertEquals("events.sms.received", sms.key)
        assertTrue(sms.fields.any { it.name == "sender" && it.fieldType == "string" })
    }

    @Test
    fun `builds required properties and enums for mcp schema`() {
        val keySchema = toMcpToolSchema(catalog.toolsByName.getValue("input_key"))

        assertEquals("object", keySchema.type)
        assertEquals(listOf("key"), keySchema.required)

        val properties = assertNotNull(keySchema.properties)
        assertEquals(1, properties.size)
        val keyProp = properties["key"] as JsonObject
        assertEquals("string", keyProp["type"]?.jsonPrimitive?.content)
        assertNotNull(keyProp["description"])
        assertEquals(
            listOf("enter", "back", "home", "recents", "delete", "tab", "escape"),
            (keyProp["enum"] as JsonArray).map { it.jsonPrimitive.content },
        )
    }

    @Test
    fun `marks required params and leaves optional params out of required`() {
        val tapSchema = toMcpToolSchema(catalog.toolsByName.getValue("input_tap"))
        assertEquals(listOf("x", "y"), tapSchema.required)
        assertEquals("number", (tapSchema.properties?.get("x") as JsonObject)["type"]?.jsonPrimitive?.content)

        val batterySchema = toMcpToolSchema(catalog.toolsByName.getValue("system_battery"))
        assertEquals(emptyList<String>(), batterySchema.required)
        assertEquals(0, batterySchema.properties?.size)
    }
}
