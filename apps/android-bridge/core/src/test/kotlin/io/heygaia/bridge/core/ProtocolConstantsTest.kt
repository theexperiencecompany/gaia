package io.heygaia.bridge.core

import kotlin.test.Test
import kotlin.test.assertEquals

class ProtocolConstantsTest {
    @Test
    fun `loads generated Android liveness and frame constants`() {
        assertEquals("android", ProtocolConstants.androidPlatform)
        assertEquals(240.0, ProtocolConstants.androidLiveness.heartbeatIntervalSeconds)
        assertEquals(540.0, ProtocolConstants.androidLiveness.heartbeatTimeoutSeconds)
        assertEquals(600, ProtocolConstants.androidLiveness.presenceTtlSeconds)

        assertEquals(8, ProtocolConstants.pairing.userCodeLength)
        assertEquals(900, ProtocolConstants.pairing.ttlSeconds)
        assertEquals(5, ProtocolConstants.pairing.pollIntervalSeconds)

        assertEquals(90.0, ProtocolConstants.exec.timeoutSeconds)
        assertEquals(1_000_000, ProtocolConstants.exec.maxOutputBytes)

        assertEquals("ping", ProtocolConstants.frames.ping)
        assertEquals("pong", ProtocolConstants.frames.pong)
        assertEquals("hello", ProtocolConstants.frames.hello)
        assertEquals("events.subscribe", ProtocolConstants.frames.eventsSubscribe)
        assertEquals("event", ProtocolConstants.frames.event)
        assertEquals("event.ack", ProtocolConstants.frames.eventAck)
        assertEquals("mcp.open", ProtocolConstants.frames.mcpOpen)
        assertEquals("mcp.opened", ProtocolConstants.frames.mcpOpened)
        assertEquals("mcp.close", ProtocolConstants.frames.mcpClose)
        assertEquals("mcp.msg", ProtocolConstants.frames.mcpMsg)
        assertEquals("mcp.error", ProtocolConstants.frames.mcpError)
        assertEquals("revoke", ProtocolConstants.frames.revoke)
        assertEquals("server.remove", ProtocolConstants.frames.serverRemove)
        assertEquals("exec.open", ProtocolConstants.frames.execOpen)
        assertEquals("exec.started", ProtocolConstants.frames.execStarted)
        assertEquals("exec.stdout", ProtocolConstants.frames.execStdout)
        assertEquals("exec.stderr", ProtocolConstants.frames.execStderr)
        assertEquals("exec.exit", ProtocolConstants.frames.execExit)
        assertEquals("tunnel.closed", ProtocolConstants.frames.tunnelClosed)
    }
}
