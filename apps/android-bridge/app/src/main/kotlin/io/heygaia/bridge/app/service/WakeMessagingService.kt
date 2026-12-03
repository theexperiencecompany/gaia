package io.heygaia.bridge.app.service

import android.util.Log
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import io.heygaia.bridge.app.storage.BridgeCredentials
import io.heygaia.bridge.core.ProtocolConstants

/**
 * FCM is a knock, never a work channel: a high-priority `wake` data message
 * starts the foreground service, which reconnects the normal WebSocket. The
 * server waits at most 30s for presence, so this path must be fast and silent.
 */
class WakeMessagingService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        if (message.data["t"] != ProtocolConstants.frames.wake) return
        val credentials = BridgeCredentials.get(this)
        if (!credentials.enabled || !credentials.isPaired) return
        try {
            BridgeService.start(this)
        } catch (error: IllegalStateException) {
            // Android 12+ can refuse a background FGS start; the user opening the
            // app is the documented fallback, so log and let the call fail loudly
            // on the server instead of pretending the phone woke.
            Log.w(TAG, "Could not start the bridge from a wake message", error)
        }
    }

    override fun onNewToken(token: String) {
        super.onNewToken(token)
        val credentials = BridgeCredentials.get(this)
        credentials.wakeToken = token
        if (credentials.enabled && credentials.isPaired) {
            try {
                BridgeService.refreshWakeToken(this)
            } catch (error: IllegalStateException) {
                Log.w(TAG, "Could not refresh the wake token immediately", error)
            }
        }
    }

    private companion object {
        const val TAG = "WakeMessagingService"
    }
}
