package io.heygaia.bridge.app.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import com.google.firebase.FirebaseApp
import io.heygaia.bridge.app.BridgeApi
import io.heygaia.bridge.app.BridgeRuntime
import io.heygaia.bridge.app.BuildConfig
import io.heygaia.bridge.app.pairingMessage
import io.heygaia.bridge.app.service.BridgeService
import io.heygaia.bridge.app.storage.BridgeCredentials
import io.heygaia.bridge.core.TunnelState
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : ComponentActivity() {
    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestNotificationPermission()
        setContent {
            MaterialTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    SetupScreen()
                }
            }
        }
    }

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val granted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.POST_NOTIFICATIONS,
        ) == PackageManager.PERMISSION_GRANTED
        if (!granted) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
}

private data class PairingUi(
    val starting: Boolean = false,
    val userCode: String? = null,
    val error: String? = null,
)

@Composable
private fun SetupScreen() {
    val context = LocalContext.current
    val credentials = remember { BridgeCredentials.get(context) }
    val scope = rememberCoroutineScope()
    val tunnel by BridgeRuntime.tunnel.collectAsState()

    var serverUrl by remember {
        mutableStateOf(credentials.serverUrl.ifBlank { DEFAULT_SERVER_URL })
    }
    var deviceName by remember {
        mutableStateOf(
            credentials.deviceName.ifBlank { "${Build.MANUFACTURER} ${Build.MODEL}" },
        )
    }
    var paired by remember { mutableStateOf(credentials.isPaired) }
    var enabled by remember { mutableStateOf(credentials.enabled) }
    var pairing by remember { mutableStateOf(PairingUi()) }
    val wakeAvailable = remember { FirebaseApp.getApps(context).isNotEmpty() }

    LaunchedEffect(tunnel) {
        if (tunnel is TunnelState.Revoked) {
            paired = false
            enabled = false
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("GAIA Bridge", style = MaterialTheme.typography.headlineMedium)
        Text(
            "Switch this on to let GAIA operate this phone. It stays connected in the " +
                "foreground notification; turn it off any time.",
            style = MaterialTheme.typography.bodyMedium,
        )

        ConnectionCard(tunnel = tunnel, enabled = enabled, paired = paired)

        if (!paired) {
            Card {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text("Pair this phone", fontWeight = FontWeight.SemiBold)
                    OutlinedTextField(
                        value = serverUrl,
                        onValueChange = { serverUrl = it },
                        label = { Text("Server URL") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = deviceName,
                        onValueChange = { deviceName = it },
                        label = { Text("Phone name") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = {
                            scope.launch {
                                pairing = PairingUi(starting = true)
                                try {
                                    credentials.serverUrl = serverUrl
                                    credentials.deviceName = deviceName
                                    val started = withContext(Dispatchers.IO) {
                                        BridgeApi(credentials.serverUrl)
                                            .startPairing(deviceName, BuildConfig.VERSION_NAME)
                                    }
                                    pairing = PairingUi(userCode = started.userCode)
                                    openBrowser(context, started.verificationUrl)
                                    pollUntilApproved(
                                        context = context,
                                        credentials = credentials,
                                        api = BridgeApi(credentials.serverUrl),
                                        deviceCode = started.deviceCode,
                                        intervalSeconds = started.interval,
                                        onApproved = {
                                            paired = true
                                            enabled = true
                                            pairing = PairingUi()
                                            BridgeService.start(context)
                                        },
                                        onFailed = { message -> pairing = PairingUi(error = message) },
                                    )
                                } catch (error: Exception) {
                                    pairing = PairingUi(error = error.pairingMessage())
                                }
                            }
                        },
                        enabled = !pairing.starting && serverUrl.isNotBlank(),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        if (pairing.starting && pairing.userCode == null) {
                            CircularProgressIndicator(modifier = Modifier.size(18.dp))
                        } else {
                            Text("Start pairing")
                        }
                    }
                    if (pairing.userCode != null) {
                        Text("Approve this code in your browser:", fontWeight = FontWeight.Medium)
                        Text(
                            pairing.userCode!!,
                            style = MaterialTheme.typography.headlineSmall,
                        )
                        Text("Waiting for approval…", style = MaterialTheme.typography.bodySmall)
                    }
                    pairing.error?.let { message ->
                        Text(message, color = MaterialTheme.colorScheme.error)
                    }
                }
            }
        } else {
            Card {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column {
                            Text("Connection", fontWeight = FontWeight.SemiBold)
                            Text(
                                if (enabled) "Switched on" else "Switched off",
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                        Switch(
                            checked = enabled,
                            onCheckedChange = { on ->
                                enabled = on
                                credentials.enabled = on
                                if (on) BridgeService.start(context) else BridgeService.stop(context)
                            },
                        )
                    }
                    Text(
                        if (wakeAvailable) {
                            "Recovery wake is configured: GAIA can restart the connection " +
                                "if Android stops the app."
                        } else {
                            "Recovery wake is off because this build has no Firebase " +
                                "credentials. If Android stops the app, open it again."
                        },
                        style = MaterialTheme.typography.bodySmall,
                    )
                    OutlinedButton(
                        onClick = {
                            openBatterySettings(context)
                        },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Allow background battery use")
                    }
                    TextButton(
                        onClick = {
                            credentials.forgetPairing()
                            BridgeService.stop(context)
                            paired = false
                            enabled = false
                        },
                    ) {
                        Text("Forget this phone")
                    }
                }
            }
        }
        Spacer(modifier = Modifier.height(8.dp))
        Text(
            "Unpairing here stops this app but does not revoke the phone on the server. " +
                "Remove it under Settings > Devices on the web to revoke access.",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

@Composable
private fun ConnectionCard(tunnel: TunnelState, enabled: Boolean, paired: Boolean) {
    Card {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text("Status", fontWeight = FontWeight.SemiBold)
            Text(statusText(tunnel = tunnel, enabled = enabled, paired = paired))
        }
    }
}

private fun statusText(tunnel: TunnelState, enabled: Boolean, paired: Boolean): String = when {
    !paired -> "Not paired"
    !enabled -> "Off"
    tunnel is TunnelState.Connected -> "Connected"
    tunnel is TunnelState.Connecting -> "Connecting…"
    tunnel is TunnelState.BackingOff -> "Reconnecting in ${tunnel.delayMs / 1000}s"
    tunnel is TunnelState.Revoked -> "Device revoked — pair again"
    else -> "Disconnected"
}

private suspend fun pollUntilApproved(
    context: Context,
    credentials: BridgeCredentials,
    api: BridgeApi,
    deviceCode: String,
    intervalSeconds: Int,
    onApproved: () -> Unit,
    onFailed: (String) -> Unit,
) {
    while (true) {
        delay(intervalSeconds.coerceAtLeast(1) * 1000L)
        val result = withContext(Dispatchers.IO) { api.pollPairing(deviceCode) }
        when (result.status) {
            "approved" -> {
                val refreshToken = result.refreshToken
                if (refreshToken == null) {
                    onFailed("The server approved the pairing without a credential.")
                    return
                }
                withContext(Dispatchers.IO) {
                    credentials.savePairing(credentials.serverUrl, result.deviceId, refreshToken)
                }
                onApproved()
                return
            }
            "expired", "denied" -> {
                onFailed("The pairing code expired. Start again.")
                return
            }
        }
    }
}

private fun openBrowser(context: Context, url: String) {
    context.startActivity(
        Intent(Intent.ACTION_VIEW, url.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
    )
}

private fun openBatterySettings(context: Context) {
    context.startActivity(
        Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
    )
}

private const val DEFAULT_SERVER_URL = "https://api.heygaia.io"
