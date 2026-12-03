package io.heygaia.bridge.core

import io.modelcontextprotocol.kotlin.sdk.server.Server
import io.modelcontextprotocol.kotlin.sdk.server.ServerOptions
import io.modelcontextprotocol.kotlin.sdk.types.CallToolResult
import io.modelcontextprotocol.kotlin.sdk.types.Implementation
import io.modelcontextprotocol.kotlin.sdk.types.ServerCapabilities
import io.modelcontextprotocol.kotlin.sdk.types.TextContent
import java.time.Instant
import java.util.UUID
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull

class CapabilityUnavailableException(
    val capability: String,
    val setupHint: String,
    message: String = "capability_unavailable: $setupHint",
) : RuntimeException(message)

fun interface AndroidToolHandler {
    suspend fun invoke(args: JsonObject): CallToolResult
}

/**
 * Owns the mapping from catalog tool names to on-device handlers, validates
 * arguments against the generated catalog, audits every call, and exposes the
 * whole catalog as an MCP [Server].
 */
class AndroidToolRegistry(
    private val catalog: DeviceCapabilitiesCatalog = DeviceCapabilities.catalog,
    private val auditStore: AuditLogStore? = null,
) {
    private val handlers = LinkedHashMap<String, AndroidToolHandler>()
    private val toolsByName = catalog.toolsByName

    fun register(toolName: String, handler: AndroidToolHandler): AndroidToolRegistry {
        require(toolName in toolsByName) {
            "Cannot register handler for unknown tool '$toolName'"
        }
        require(toolName !in handlers) {
            "Handler already registered for tool '$toolName'"
        }
        handlers[toolName] = handler
        return this
    }

    fun registeredToolNames(): Set<String> = handlers.keys.toSet()

    suspend fun dispatch(toolName: String, args: JsonObject = JsonObject(emptyMap())): CallToolResult {
        val tool = toolsByName[toolName]
            ?: throw IllegalArgumentException("Unknown tool '$toolName'")

        val validationError = validate(tool, args)
        if (validationError != null) {
            audit(toolName, args, outcome = "invalid_args")
            return errorResult(validationError)
        }

        val handler = handlers[toolName]
        if (handler == null) {
            audit(toolName, args, outcome = "capability_unavailable")
            return unavailableResult(tool)
        }

        val result = try {
            handler.invoke(args)
        } catch (ex: CapabilityUnavailableException) {
            audit(toolName, args, outcome = "capability_unavailable")
            return errorResult("capability_unavailable: ${ex.setupHint}")
        } catch (err: Throwable) {
            audit(toolName, args, outcome = "error: ${err.message ?: err.javaClass.simpleName}")
            throw err
        }

        audit(toolName, args, outcome = if (result.isError == true) "error" else "ok")
        return result
    }

    fun buildServer(
        serverInfo: Implementation = Implementation(name = "gaia-android-bridge", version = "0.1.0"),
    ): Server {
        val server = Server(
            serverInfo = serverInfo,
            options = ServerOptions(
                capabilities = ServerCapabilities(
                    tools = ServerCapabilities.Tools(listChanged = false),
                ),
            ),
        )
        catalog.tools.forEach { tool ->
            server.addTool(
                name = tool.name,
                description = tool.description,
                inputSchema = toMcpToolSchema(tool),
            ) { request ->
                dispatch(tool.name, request.arguments ?: JsonObject(emptyMap()))
            }
        }
        return server
    }

    private suspend fun audit(toolName: String, args: JsonObject, outcome: String) {
        val store = auditStore ?: return
        store.record(
            AuditRecord(
                id = UUID.randomUUID().toString(),
                occurredAtIso = Instant.now().toString(),
                kind = AuditKind.TOOL,
                capability = toolName,
                argSummary = summarizeArgs(args.toString()),
                outcome = outcome,
            ),
        )
    }

    private fun validate(tool: ToolSpec, args: JsonObject): String? {
        for (param in tool.params) {
            val value = args[param.name]
            val present = value != null && value !is JsonNull
            if (!present) {
                if (param.required) return "missing required argument '${param.name}'"
                continue
            }
            if (!matchesType(param.jsonType, value)) {
                return "argument '${param.name}' must be ${param.jsonType}"
            }
        }
        return null
    }

    private fun matchesType(jsonType: String, value: JsonElement): Boolean = when (jsonType) {
        "string" -> value is JsonPrimitive && value.isString
        "boolean" -> value is JsonPrimitive && !value.isString && value.booleanOrNull != null
        "integer" -> value is JsonPrimitive && !value.isString && value.intOrNull != null
        "number" -> value is JsonPrimitive && !value.isString && value.doubleOrNull != null
        else -> true
    }

    private fun unavailableResult(tool: ToolSpec): CallToolResult {
        val hint = tool.setupHint.ifBlank { "capability '${tool.name}' is not available on this device" }
        return errorResult("capability_unavailable: $hint")
    }

    private fun errorResult(text: String): CallToolResult = CallToolResult(
        content = listOf(TextContent(text = text)),
        isError = true,
    )

    companion object {
        const val SERVER_KEY: String = "android"
    }
}
