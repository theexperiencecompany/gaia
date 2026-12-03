package io.heygaia.bridge.core

import io.modelcontextprotocol.kotlin.sdk.types.ToolSchema
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

@Serializable
data class DeviceCapabilitiesCatalog(
    val version: Int,
    val serverKey: String,
    val tools: List<ToolSpec>,
    val special: List<SpecialSpec> = emptyList(),
    val events: List<EventSpec> = emptyList(),
) {
    val toolsByName: Map<String, ToolSpec> get() = tools.associateBy(ToolSpec::name)
    val eventsByKey: Map<String, EventSpec> get() = events.associateBy(EventSpec::key)
    val eventsByType: Map<String, EventSpec> get() = events.associateBy(EventSpec::eventType)
}

@Serializable
data class ToolSpec(
    val name: String,
    val namespace: String,
    val kind: String,
    val worksLocked: Boolean = false,
    val backend: String = "",
    val setupHint: String = "",
    val description: String,
    val params: List<ToolParamSpec> = emptyList(),
)

@Serializable
data class ToolParamSpec(
    val name: String,
    val jsonType: String,
    val description: String = "",
    val required: Boolean = false,
    val enumValues: List<String> = emptyList(),
)

@Serializable
data class SpecialSpec(
    val name: String,
    val kind: String,
    val worksLocked: Boolean = false,
    val description: String,
)

@Serializable
data class EventSpec(
    val key: String,
    val eventType: String,
    val kind: String,
    val worksLocked: Boolean = false,
    val description: String,
    val fields: List<EventFieldSpec> = emptyList(),
)

@Serializable
data class EventFieldSpec(
    val name: String,
    val fieldType: String,
    val description: String = "",
)

/** Builds the MCP input schema for one catalog [ToolSpec]. */
fun toMcpToolSchema(tool: ToolSpec): ToolSchema = ToolSchema(
    properties = buildJsonObject {
        tool.params.forEach { param ->
            put(
                param.name,
                buildJsonObject {
                    put("type", param.jsonType)
                    if (param.description.isNotBlank()) {
                        put("description", param.description)
                    }
                    if (param.enumValues.isNotEmpty()) {
                        put(
                            "enum",
                            buildJsonArray {
                                param.enumValues.forEach { add(JsonPrimitive(it)) }
                            },
                        )
                    }
                },
            )
        }
    },
    required = tool.params.filter { it.required }.map { it.name },
)

object DeviceCapabilities {
    private const val RESOURCE_PATH = "/device-capabilities.generated.json"
    private val json = Json { ignoreUnknownKeys = true }

    val catalog: DeviceCapabilitiesCatalog by lazy {
        val stream = DeviceCapabilities::class.java.getResourceAsStream(RESOURCE_PATH)
            ?: error("Missing generated capabilities resource: $RESOURCE_PATH")
        stream.bufferedReader().use { reader ->
            json.decodeFromString(DeviceCapabilitiesCatalog.serializer(), reader.readText())
        }
    }
}
