package io.heygaia.bridge.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer

class PairingClientTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test
    fun `performs RFC 8628 start, poll, token exchange and server registration`() {
        MockWebServer().use { server ->
            server.enqueue(
                MockResponse().setBody(
                    """{"device_code":"dev-code","user_code":"ABCD-2345","verification_url":"https://heygaia.io/settings/devices/approve?code=ABCD-2345","expires_in":900,"interval":5}""",
                ),
            )
            server.enqueue(
                MockResponse().setBody(
                    """{"status":"approved","device_id":"dev-1","refresh_token":"ref-1"}""",
                ),
            )
            server.enqueue(
                MockResponse().setBody(
                    """{"access_token":"jwt-1","expires_in":900,"refresh_token":"ref-2"}""",
                ),
            )
            server.enqueue(MockResponse().setBody("""{"ok":true}"""))

            val client = PairingClient(baseUrl = server.url("/").toString())

            val started = client.startPairing(name = "Moto G", daemonVersion = "0.1.0")
            assertEquals("ABCD-2345", started.userCode)
            val startReq = server.takeRequest()
            assertEquals("/api/v1/device/pair/start", startReq.path)
            val startJson = json.parseToJsonElement(startReq.body.readUtf8()).jsonObject
            assertEquals("android", startJson["platform"]?.jsonPrimitive?.content)
            assertEquals("Moto G", startJson["name"]?.jsonPrimitive?.content)

            val polled = client.pollPairing("dev-code")
            assertEquals("approved", polled.status)
            assertEquals("ref-1", polled.refreshToken)

            val token = client.exchangeToken("ref-1")
            assertEquals("jwt-1", token.accessToken)
            assertEquals("ref-2", token.refreshToken)

            client.registerServer(accessToken = "jwt-1", serverKey = "android", displayName = "Phone")
            val regReq = server.takeRequest() // poll
            assertEquals("/api/v1/device/pair/poll", regReq.path)
            val tokReq = server.takeRequest() // token
            assertEquals("/api/v1/device/token", tokReq.path)
            val srvReq = server.takeRequest() // servers
            assertEquals("/api/v1/device/servers", srvReq.path)
            assertEquals("Bearer jwt-1", srvReq.getHeader("Authorization"))
            val srvJson = json.parseToJsonElement(srvReq.body.readUtf8()).jsonObject
            assertEquals("android", srvJson["server_key"]?.jsonPrimitive?.content)
        }
    }

    @Test
    fun `raises DeviceCredentialRejectedException on 401 token exchange`() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(401).setBody("""{"detail":"revoked"}"""))
            val client = PairingClient(baseUrl = server.url("/").toString())
            assertFailsWith<DeviceCredentialRejectedException> {
                client.exchangeToken("expired-ref")
            }
        }
    }

    @Test
    fun `derives wss url from https base url`() {
        val client = PairingClient("https://api.heygaia.io/")
        assertEquals("wss://api.heygaia.io/api/v1/ws/device", client.webSocketUrl())
    }
}
