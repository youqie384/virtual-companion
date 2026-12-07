package com.vc.companion.core

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.vc.companion.BuildConfig
import java.util.UUID

class SettingsStore(context: Context) {

    private val prefs: SharedPreferences = createSecurePrefs(context)

    private fun createSecurePrefs(context: Context): SharedPreferences {
        val open = {
            EncryptedSharedPreferences.create(
                context,
                "vc_secure",
                MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
        }
        return runCatching { open() }.getOrElse {
            runCatching { context.deleteSharedPreferences("vc_secure") }
            open()
        }
    }

    var serverUrl: String
        get() = prefs.getString("server_url", "http://10.0.2.2:8000") ?: "http://10.0.2.2:8000"
        set(value) = prefs.edit().putString("server_url", value.trimEnd('/')).apply()

    var accountId: String?
        get() = prefs.getString("account_id", null)
        set(value) = prefs.edit().putString("account_id", value).apply()

    var deviceId: String
        get() {
            val existing = prefs.getString("device_id", null)
            if (existing != null) return existing
            val created = "dev_" + UUID.randomUUID().toString().replace("-", "").take(16)
            prefs.edit().putString("device_id", created).apply()
            return created
        }
        set(value) = prefs.edit().putString("device_id", value).apply()

    var credential: String?
        get() = prefs.getString("credential", null)
        set(value) = prefs.edit().putString("credential", value).apply()

    var userToken: String?
        get() = prefs.getString("user_token", null)
        set(value) = prefs.edit().putString("user_token", value).apply()

    var hmacKeyB64: String?
        get() = prefs.getString("hmac_key_b64", null)
        set(value) = prefs.edit().putString("hmac_key_b64", value).apply()

    var mqttHost: String
        get() = prefs.getString("mqtt_host", "10.0.2.2") ?: "10.0.2.2"
        set(value) = prefs.edit().putString("mqtt_host", value).apply()

    var mqttPort: Int
        get() = prefs.getInt("mqtt_port", 1883)
        set(value) = prefs.edit().putInt("mqtt_port", value).apply()

    var mqttUseTls: Boolean
        get() = prefs.getBoolean("mqtt_use_tls", !BuildConfig.DEBUG || mqttPort == 8883)
        set(value) = prefs.edit().putBoolean("mqtt_use_tls", value).apply()

    var audioEnabled: Boolean
        get() = prefs.getBoolean("audio_enabled", false)
        set(value) = prefs.edit().putBoolean("audio_enabled", value).apply()

    var batteryFloorPct: Int
        get() = prefs.getInt("battery_floor_pct", 15)
        set(value) = prefs.edit().putInt("battery_floor_pct", value.coerceIn(5, 50)).apply()

    /** 屏幕读取：仅在用户主动开启后，才把当前界面的可见文字作为事件上报。 */
    var screenReadEnabled: Boolean
        get() = prefs.getBoolean("screen_read_enabled", false)
        set(value) = prefs.edit().putBoolean("screen_read_enabled", value).apply()

    /** 高权限模式：在有效期内，设备操作草稿无需逐次确认；30 分钟后自动失效。 */
    var highPrivilegeUntilMs: Long
        get() = prefs.getLong("high_privilege_until_ms", 0L)
        set(value) = prefs.edit().putLong("high_privilege_until_ms", value).apply()

    fun highPrivilegeActive(): Boolean = System.currentTimeMillis() < highPrivilegeUntilMs

    fun enableHighPrivilege(minutes: Long = 30) {
        highPrivilegeUntilMs = System.currentTimeMillis() + minutes * 60_000
    }

    fun disableHighPrivilege() {
        highPrivilegeUntilMs = 0L
    }

    fun probeEnabled(id: String, default: Boolean = true): Boolean =
        prefs.getBoolean("probe_enabled_$id", default)

    fun setProbeEnabled(id: String, enabled: Boolean) {
        prefs.edit().putBoolean("probe_enabled_$id", enabled).apply()
    }

    fun probeIntervalMs(id: String, defaultMs: Long): Long =
        prefs.getLong("probe_interval_$id", defaultMs).coerceIn(5_000, 6 * 3600_000)

    fun setProbeIntervalMs(id: String, intervalMs: Long) {
        prefs.edit().putLong("probe_interval_$id", intervalMs.coerceIn(5_000, 6 * 3600_000)).apply()
    }

    var onboardingDone: Boolean
        get() = prefs.getBoolean("onboarding_done", false)
        set(value) = prefs.edit().putBoolean("onboarding_done", value).apply()

    val paired: Boolean
        get() = !credential.isNullOrBlank() && !accountId.isNullOrBlank()

    fun savePairing(
        accountId: String,
        credential: String,
        userToken: String?,
        hmacKeyB64: String?,
        mqttHost: String,
        mqttPort: Int,
    ) {
        prefs.edit()
            .putString("account_id", accountId)
            .putString("credential", credential)
            .putString("user_token", userToken)
            .putString("hmac_key_b64", hmacKeyB64)
            .putString("mqtt_host", mqttHost)
            .putInt("mqtt_port", mqttPort)
            .apply()
    }

    fun unpair() {
        prefs.edit()
            .remove("account_id")
            .remove("credential")
            .remove("user_token")
            .remove("hmac_key_b64")
            .remove("onboarding_done")
            .apply()
    }
}
