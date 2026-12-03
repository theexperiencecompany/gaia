package io.heygaia.bridge.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions

class GaiaBridgeApp : Application() {
    override fun onCreate() {
        super.onCreate()
        createNotificationChannels()
        initializeFirebase()
    }

    private fun createNotificationChannels() {
        val manager = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(
            BRIDGE_CHANNEL_ID,
            getString(R.string.channel_bridge_name),
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = getString(R.string.channel_bridge_description)
            setShowBadge(false)
        }
        manager.createNotificationChannel(channel)
    }

    /**
     * Firebase is optional and configured from build-time values instead of a
     * google-services.json, so a build without Firebase credentials still runs
     * the tunnel; only recovery wake is disabled.
     */
    private fun initializeFirebase() {
        if (FirebaseApp.getApps(this).isNotEmpty()) return
        if (BuildConfig.FIREBASE_APP_ID.isBlank() || BuildConfig.FIREBASE_PROJECT_ID.isBlank()) return

        val options = FirebaseOptions.Builder()
            .setApplicationId(BuildConfig.FIREBASE_APP_ID)
            .setApiKey(BuildConfig.FIREBASE_API_KEY)
            .setProjectId(BuildConfig.FIREBASE_PROJECT_ID)
            .setGcmSenderId(BuildConfig.FIREBASE_SENDER_ID)
            .build()
        FirebaseApp.initializeApp(this, options)
    }

    companion object {
        const val BRIDGE_CHANNEL_ID = "gaia_bridge_connection"
        const val NOTIFICATION_ID = 1907
    }
}
