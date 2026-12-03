package io.heygaia.bridge.core

import java.io.IOException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

@Serializable
data class StartPairingRequestPayload(
    val name: String,
    val platform: String = ProtocolConstants.androidPlatform,
    @SerialName("daemon_version") val daemonVersion: String? = null,
)

@Serializable
data class StartPairingResponsePayload(
    @SerialName("device_code") val deviceCode: String,
    @SerialName("user_code") val userCode: String,
    @SerialName("verification_url") val verificationUrl: String,
    @SerialName("expires_in") val expiresIn: Int,
    val interval: Int,
)

@Serializable
data class PollPairingRequestPayload(
    @SerialName("device_code") val deviceCode: String,
)

@Serializable
data class PollPairingResponsePayload(
    val status: String,
    @SerialName("device_id") val deviceId: String? = null,
    @SerialName("refresh_token") val refreshToken: String? = null,
)

@Serializable
data class DeviceTokenRequestPayload(
    @SerialName("refresh_token") val refreshToken: String,
)

@Serializable
data class DeviceTokenResponsePayload(
    @SerialName("access_token") val accessToken: String,
    @SerialName("expires_in") val expiresIn: Int,
    @SerialName("refresh_token") val refreshToken: String,
)

@Serializable
data class RegisterWakeTokenRequestPayload(
    val token: String,
)

@Serializable
data class RegisterServerRequestPayload(
    @SerialName("server_key") val serverKey: String,
    @SerialName("display_name") val displayName: String,
    val kind: String = "url",
)

open class BridgeApiException(
    val statusCode: Int,
    message: String,
) : IOException(message)

class DeviceCredentialRejectedException(
    statusCode: Int,
    message: String,
) : BridgeApiException(statusCode, message)

class PairingClient(
    baseUrl: String,
    private val httpClient: OkHttpClient = OkHttpClient(),
) {
    private val normalizedBaseUrl = baseUrl.trimEnd('/')
    private val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = false
    }
    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    fun startPairing(
        name: String,
        daemonVersion: String? = null,
    ): StartPairingResponsePayload = postJson(
        path = "/api/v1/device/pair/start",
        requestSerializer = StartPairingRequestPayload.serializer(),
        responseSerializer = StartPairingResponsePayload.serializer(),
        payload = StartPairingRequestPayload(name = name, daemonVersion = daemonVersion),
    )

    fun pollPairing(deviceCode: String): PollPairingResponsePayload = postJson(
        path = "/api/v1/device/pair/poll",
        requestSerializer = PollPairingRequestPayload.serializer(),
        responseSerializer = PollPairingResponsePayload.serializer(),
        payload = PollPairingRequestPayload(deviceCode = deviceCode),
    )

    fun exchangeToken(refreshToken: String): DeviceTokenResponsePayload = postJson(
        path = "/api/v1/device/token",
        requestSerializer = DeviceTokenRequestPayload.serializer(),
        responseSerializer = DeviceTokenResponsePayload.serializer(),
        payload = DeviceTokenRequestPayload(refreshToken = refreshToken),
    )

    fun registerServer(
        accessToken: String,
        serverKey: String,
        displayName: String,
        kind: String = "url",
    ) {
        val body = json.encodeToString(
            RegisterServerRequestPayload.serializer(),
            RegisterServerRequestPayload(
                serverKey = serverKey,
                displayName = displayName,
                kind = kind,
            ),
        )
        val request = Request.Builder()
            .url("$normalizedBaseUrl/api/v1/device/servers")
            .header("Authorization", "Bearer $accessToken")
            .post(body.toRequestBody(jsonMediaType))
            .build()
        httpClient.newCall(request).execute().use { response ->
            val raw = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                throw apiException(response.code, raw)
            }
        }
    }

    fun registerWakeToken(accessToken: String, token: String) {
        postAuthorized(
            path = "/api/v1/device/wake-token",
            accessToken = accessToken,
            body = json.encodeToString(
                RegisterWakeTokenRequestPayload.serializer(),
                RegisterWakeTokenRequestPayload(token = token),
            ),
        )
    }

    fun removeWakeToken(accessToken: String) {
        val request = Request.Builder()
            .url("$normalizedBaseUrl/api/v1/device/wake-token")
            .header("Authorization", "Bearer $accessToken")
            .delete()
            .build()
        httpClient.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw apiException(response.code, response.body?.string().orEmpty())
            }
        }
    }

    fun webSocketUrl(): String {
        val wsBase = when {
            normalizedBaseUrl.startsWith("https://") ->
                "wss://${normalizedBaseUrl.removePrefix("https://")}"
            normalizedBaseUrl.startsWith("http://") ->
                "ws://${normalizedBaseUrl.removePrefix("http://")}"
            else -> normalizedBaseUrl
        }
        return "$wsBase/api/v1/ws/device"
    }

    private fun postAuthorized(path: String, accessToken: String, body: String) {
        val request = Request.Builder()
            .url("$normalizedBaseUrl$path")
            .header("Authorization", "Bearer $accessToken")
            .post(body.toRequestBody(jsonMediaType))
            .build()
        httpClient.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw apiException(response.code, response.body?.string().orEmpty())
            }
        }
    }

    private fun <Req, Resp> postJson(
        path: String,
        requestSerializer: kotlinx.serialization.SerializationStrategy<Req>,
        responseSerializer: kotlinx.serialization.DeserializationStrategy<Resp>,
        payload: Req,
    ): Resp {
        val body = json.encodeToString(requestSerializer, payload)
        val request = Request.Builder()
            .url("$normalizedBaseUrl$path")
            .post(body.toRequestBody(jsonMediaType))
            .build()
        httpClient.newCall(request).execute().use { response ->
            val raw = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                throw apiException(response.code, raw)
            }
            return json.decodeFromString(responseSerializer, raw)
        }
    }

    private fun apiException(code: Int, rawBody: String): BridgeApiException {
        val detail = rawBody.ifBlank { "HTTP $code" }
        return if (code == 401 || code == 403) {
            DeviceCredentialRejectedException(code, "Device credential rejected ($code): $detail")
        } else {
            BridgeApiException(code, "Device bridge API error ($code): $detail")
        }
    }
}
