package io.heygaia.bridge.app.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import io.heygaia.bridge.app.storage.BridgeCredentials

/** Brings the tunnel back after a reboot when the user had it switched on. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED &&
            intent.action != Intent.ACTION_LOCKED_BOOT_COMPLETED
        ) {
            return
        }
        val credentials = BridgeCredentials.get(context)
        if (!credentials.enabled || !credentials.isPaired) return
        try {
            BridgeService.start(context)
        } catch (error: IllegalStateException) {
            Log.w(TAG, "Could not start the bridge after boot", error)
        }
    }

    private companion object {
        const val TAG = "BootReceiver"
    }
}
