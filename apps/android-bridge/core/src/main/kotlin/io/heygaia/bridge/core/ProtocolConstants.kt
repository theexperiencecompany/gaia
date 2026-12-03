package io.heygaia.bridge.core

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

@Serializable
data class AndroidLivenessConfig(
    val heartbeatIntervalSeconds: Double,
    val heartbeatTimeoutSeconds: Double,
    val presenceTtlSeconds: Int,
)

@Serializable
data class PairingProtocolConfig(
    val userCodeLength: Int,
    val userCodeAlphabet: String,
    val ttlSeconds: Int,
    val pollIntervalSeconds: Int,
)

@Serializable
data class ExecProtocolConfig(
    val timeoutSeconds: Double,
    val maxOutputBytes: Int,
)

@Serializable
data class FrameNames(
    val ping: String,
    val pong: String,
    val hello: String,
    val eventsSubscribe: String,
    val event: String,
    val eventAck: String,
    val mcpOpen: String,
    val mcpOpened: String,
    val mcpClose: String,
    val mcpMsg: String,
    val mcpError: String,
    val revoke: String,
    val serverRemove: String,
    val execOpen: String,
    val execStarted: String,
    val execStdout: String,
    val execStderr: String,
    val execExit: String,
    val tunnelClosed: String,
    val wake: String,
)

@Serializable
data class DeviceProtocol(
    val androidPlatform: String,
    val androidLiveness: AndroidLivenessConfig,
    val pairing: PairingProtocolConfig,
    val exec: ExecProtocolConfig,
    val frames: FrameNames,
)

object ProtocolConstants {
    private const val RESOURCE_PATH = "/device-protocol.generated.json"
    private val json = Json { ignoreUnknownKeys = false }

    val protocol: DeviceProtocol by lazy {
        val stream = ProtocolConstants::class.java.getResourceAsStream(RESOURCE_PATH)
            ?: error("Missing generated protocol resource: $RESOURCE_PATH")
        stream.bufferedReader().use { reader ->
            json.decodeFromString(DeviceProtocol.serializer(), reader.readText())
        }
    }

    val androidPlatform: String get() = protocol.androidPlatform
    val androidLiveness: AndroidLivenessConfig get() = protocol.androidLiveness
    val pairing: PairingProtocolConfig get() = protocol.pairing
    val exec: ExecProtocolConfig get() = protocol.exec
    val frames: FrameNames get() = protocol.frames
}
