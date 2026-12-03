package io.heygaia.bridge.app.service

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import io.heygaia.bridge.app.BridgeApi
import io.heygaia.bridge.app.BridgeRuntime
import io.heygaia.bridge.app.GaiaBridgeApp
import io.heygaia.bridge.app.R
import io.heygaia.bridge.app.mcp.AndroidMcpServer
import io.heygaia.bridge.app.storage.BridgeCredentials
import io.heygaia.bridge.app.ui.MainActivity
import io.heygaia.bridge.core.BridgeMcpSessionHost
import io.heygaia.bridge.core.BridgeTunnelClient
import io.heygaia.bridge.core.DeviceCredentialRejectedException
import io.heygaia.bridge.core.TunnelState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException

/**
 * Holds the bridge tunnel as a foreground service.
 *
 * The service is the app's whole purpose: a paired phone keeps one WebSocket to
 * GAIA while switched on, reconnects on network changes and after the process is
 * recreated, and stops only when the user turns the kill switch off or the
 * server revokes the device.
 */
class BridgeService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var credentials: BridgeCredentials
    private lateinit var api: BridgeApi
    private var loopJob: Job? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    @Volatile
    private var foregroundStarted = false

    @Volatile
    private var lastAccessToken: String = ""

    override fun onCreate() {
        super.onCreate()
        credentials = BridgeCredentials.get(this)
        api = BridgeApi(credentials.serverUrl)
        scope.launch {
            BridgeRuntime.tunnel.collect { state -> updateNotification(state) }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            credentials.enabled = false
            stopSelf()
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_WAKE_TOKEN) {
            startForegroundNow()
            scope.launch { registerWakeWithFreshToken() }
            return START_STICKY
        }
        if (!credentials.enabled || !credentials.isPaired) {
            stopSelf()
            return START_NOT_STICKY
        }

        startForegroundNow()
        api = BridgeApi(credentials.serverUrl)
        startLoop()
        registerNetworkCallback()
        requestWakeToken()
        return START_STICKY
    }

    override fun onDestroy() {
        unregisterNetworkCallback()
        scope.cancel()
        BridgeRuntime.setTunnel(TunnelState.Disconnected)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun startLoop() {
        loopJob?.cancel()
        loopJob = scope.launch {
            val host = BridgeMcpSessionHost(
                mapOf(AndroidMcpServer.SERVER_KEY to AndroidMcpServer.build(this@BridgeService)),
            )
            val tunnel = BridgeTunnelClient(
                wsUrl = api.webSocketUrl(),
                mcpHost = host,
                onRevoked = {
                    credentials.forgetPairing()
                    stopSelf()
                },
            )
            launch {
                tunnel.state.collect { state -> BridgeRuntime.setTunnel(state) }
            }
            try {
                tunnel.runReconnectLoop(
                    refreshCredential = { refreshAccessToken() },
                    scope = this,
                )
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                Log.w(TAG, "Tunnel loop stopped", error)
            }
        }
    }

    private suspend fun refreshAccessToken(): String = withContext(Dispatchers.IO) {
        val refresh = credentials.refreshToken
            ?: throw DeviceCredentialRejectedException(401, "This phone is not paired.")
        val response = api.exchangeToken(refresh)
        credentials.refreshToken = response.refreshToken
        lastAccessToken = response.accessToken
        registerWakeTokenIfReady(response.accessToken)
        response.accessToken
    }

    /** Best-effort: a wake registration failure must never break the tunnel itself. */
    private fun registerWakeTokenIfReady(accessToken: String) {
        val wakeToken = credentials.wakeToken ?: return
        try {
            api.registerWakeToken(accessToken, wakeToken)
        } catch (error: IOException) {
            Log.w(TAG, "Could not register the wake token", error)
        }
    }

    private suspend fun registerWakeWithFreshToken() {
        if (credentials.wakeToken == null) requestWakeToken()
        try {
            refreshAccessToken()
        } catch (error: Exception) {
            Log.w(TAG, "Could not refresh before registering the wake token", error)
        }
    }

    private fun requestWakeToken() {
        if (FirebaseApp.getApps(this).isEmpty()) return
        FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
            if (!task.isSuccessful) {
                Log.w(TAG, "Could not obtain an FCM token", task.exception)
                return@addOnCompleteListener
            }
            val token = task.result ?: return@addOnCompleteListener
            credentials.wakeToken = token
            val accessToken = lastAccessToken
            if (accessToken.isNotBlank()) {
                scope.launch(Dispatchers.IO) { registerWakeTokenIfReady(accessToken) }
            }
        }
    }

    private fun registerNetworkCallback() {
        if (networkCallback != null) return
        val manager = getSystemService(ConnectivityManager::class.java) ?: return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (BridgeRuntime.tunnel.value !is TunnelState.Connected) {
                    startLoop()
                }
            }
        }
        manager.registerDefaultNetworkCallback(callback)
        networkCallback = callback
    }

    private fun unregisterNetworkCallback() {
        val callback = networkCallback ?: return
        getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(callback)
        networkCallback = null
    }

    private fun startForegroundNow() {
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            0
        }
        ServiceCompat.startForeground(this, GaiaBridgeApp.NOTIFICATION_ID, buildNotification(), type)
        foregroundStarted = true
    }

    private fun updateNotification(state: TunnelState) {
        if (!credentials.enabled || !foregroundStarted) return
        val text = when (state) {
            is TunnelState.Connected -> getString(R.string.notification_text)
            else -> getString(R.string.notification_text_disconnected)
        }
        val manager = getSystemService(android.app.NotificationManager::class.java)
        manager.notify(GaiaBridgeApp.NOTIFICATION_ID, buildNotification(text))
    }

    private fun buildNotification(
        text: String = getString(R.string.notification_text_disconnected),
    ): Notification {
        val open = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val stop = PendingIntent.getService(
            this,
            1,
            Intent(this, BridgeService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, GaiaBridgeApp.BRIDGE_CHANNEL_ID)
            .setContentTitle(getString(R.string.notification_title))
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_stat_bridge)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open)
            .addAction(0, getString(R.string.notification_stop), stop)
            .build()
    }

    companion object {
        private const val TAG = "BridgeService"
        private const val ACTION_STOP = "io.heygaia.bridge.action.STOP"
        private const val ACTION_WAKE_TOKEN = "io.heygaia.bridge.action.WAKE_TOKEN"

        fun start(context: Context) {
            ContextCompat.startForegroundService(
                context,
                Intent(context, BridgeService::class.java),
            )
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, BridgeService::class.java))
        }

        fun refreshWakeToken(context: Context) {
            ContextCompat.startForegroundService(
                context,
                Intent(context, BridgeService::class.java).setAction(ACTION_WAKE_TOKEN),
            )
        }
    }
}
