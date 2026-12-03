package io.heygaia.bridge.app.storage

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * The phone's pairing state and user preferences, in one encrypted store.
 *
 * The refresh credential is the long-lived secret that authorizes this install;
 * it rotates on every exchange, so it is written back immediately after each
 * successful refresh. Only the app process can read this file.
 */
class BridgeCredentials private constructor(context: Context) {
    private val prefs: SharedPreferences = EncryptedSharedPreferences.create(
        context,
        FILE_NAME,
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )

    var serverUrl: String
        get() = prefs.getString(KEY_SERVER_URL, "") ?: ""
        set(value) = prefs.edit { putString(KEY_SERVER_URL, value.trim().trimEnd('/')) }

    var deviceName: String
        get() = prefs.getString(KEY_DEVICE_NAME, "") ?: ""
        set(value) = prefs.edit { putString(KEY_DEVICE_NAME, value) }

    var deviceId: String?
        get() = prefs.getString(KEY_DEVICE_ID, null)
        set(value) = prefs.edit { putString(KEY_DEVICE_ID, value) }

    var refreshToken: String?
        get() = prefs.getString(KEY_REFRESH_TOKEN, null)
        set(value) = prefs.edit { putString(KEY_REFRESH_TOKEN, value) }

    var wakeToken: String?
        get() = prefs.getString(KEY_WAKE_TOKEN, null)
        set(value) = prefs.edit { putString(KEY_WAKE_TOKEN, value) }

    var enabled: Boolean
        get() = prefs.getBoolean(KEY_ENABLED, false)
        set(value) = prefs.edit { putBoolean(KEY_ENABLED, value) }

    val isPaired: Boolean
        get() = !refreshToken.isNullOrBlank() && serverUrl.isNotBlank()

    fun savePairing(serverUrl: String, deviceId: String?, refreshToken: String) {
        prefs.edit {
            putString(KEY_SERVER_URL, serverUrl.trim().trimEnd('/'))
            putString(KEY_DEVICE_ID, deviceId)
            putString(KEY_REFRESH_TOKEN, refreshToken)
            putBoolean(KEY_ENABLED, true)
        }
    }

    fun forgetPairing() {
        prefs.edit {
            remove(KEY_DEVICE_ID)
            remove(KEY_REFRESH_TOKEN)
            remove(KEY_WAKE_TOKEN)
            putBoolean(KEY_ENABLED, false)
        }
    }

    companion object {
        private const val FILE_NAME = "gaia_bridge_credentials"
        private const val KEY_SERVER_URL = "server_url"
        private const val KEY_DEVICE_NAME = "device_name"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_REFRESH_TOKEN = "refresh_token"
        private const val KEY_WAKE_TOKEN = "wake_token"
        private const val KEY_ENABLED = "enabled"

        @Volatile
        private var instance: BridgeCredentials? = null

        fun get(context: Context): BridgeCredentials =
            instance ?: synchronized(this) {
                instance ?: BridgeCredentials(context.applicationContext).also { instance = it }
            }
    }
}
