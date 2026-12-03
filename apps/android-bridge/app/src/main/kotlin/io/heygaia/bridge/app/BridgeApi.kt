package io.heygaia.bridge.app

import io.heygaia.bridge.core.BridgeApiException
import io.heygaia.bridge.core.DeviceTokenResponsePayload
import io.heygaia.bridge.core.PairingClient
import io.heygaia.bridge.core.PollPairingResponsePayload
import io.heygaia.bridge.core.StartPairingResponsePayload
import java.io.IOException

/** Thin adapter over the shared pairing client for the app's suspend call sites. */
class BridgeApi(baseUrl: String) {
    private val client = PairingClient(baseUrl)

    fun startPairing(name: String, version: String): StartPairingResponsePayload =
        client.startPairing(name = name, daemonVersion = version)

    fun pollPairing(deviceCode: String): PollPairingResponsePayload = client.pollPairing(deviceCode)

    fun exchangeToken(refreshToken: String): DeviceTokenResponsePayload =
        client.exchangeToken(refreshToken)

    fun registerWakeToken(accessToken: String, token: String) =
        client.registerWakeToken(accessToken, token)

    fun removeWakeToken(accessToken: String) = client.removeWakeToken(accessToken)

    fun webSocketUrl(): String = client.webSocketUrl()
}

/** A benign failure a pairing screen can show verbatim. */
class PairingFailure(message: String, cause: Throwable? = null) : IOException(message, cause)

internal fun Throwable.pairingMessage(): String = when (this) {
    is BridgeApiException -> message ?: "The server rejected the request."
    else -> message ?: "Could not reach the server."
}
