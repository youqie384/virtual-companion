package com.vc.companion.probe

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.util.Log
import androidx.core.content.ContextCompat
import com.vc.companion.core.SettingsStore
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.port.v1.SensorCapability

/**
 * AWARE 式 provider：能力清单来自已注册探针，而不是在 MQTT 端口里硬编码。
 * 统一处理启停、电量策略、远程 ConfigUpdate 与健康状态。
 */
class ProbeManager(
    private val context: Context,
    private val pipeline: EventPipeline,
    private val settings: SettingsStore,
) {
    private val probes = LinkedHashMap<String, SensorProbe>()
    private var batteryPct: Int = 100
    private var charging: Boolean = true
    private var batteryWatching = false

    private val batteryReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = applyBatteryIntent(intent)
    }

    fun register(probe: SensorProbe) {
        probes[probe.id] = probe
    }

    fun get(id: String): SensorProbe? = probes[id]

    fun isEnabled(id: String): Boolean =
        if (id == "audio") settings.audioEnabled else settings.probeEnabled(id)

    fun startAll() {
        probes.values.forEach { probe ->
            if (isEnabled(probe.id) && !isLowBatterySensitive(probe)) probe.start()
        }
    }

    fun stopAll() {
        probes.values.forEach { it.stop() }
        stopBatteryWatch()
    }

    private fun isLowBatterySensitive(probe: SensorProbe): Boolean =
        probe.batterySensitive && !charging && batteryPct <= settings.batteryFloorPct

    /** MED-3：电量策略不依赖 EnvProbe 是否被用户关闭。 */
    fun startBatteryWatch() {
        if (batteryWatching) return
        ContextCompat.registerReceiver(
            context,
            batteryReceiver,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        batteryWatching = true
        context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))?.let(::applyBatteryIntent)
    }

    fun stopBatteryWatch() {
        if (!batteryWatching) return
        runCatching { context.unregisterReceiver(batteryReceiver) }
        batteryWatching = false
    }

    private fun applyBatteryIntent(intent: Intent) {
        val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, batteryPct)
        val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100).coerceAtLeast(1)
        val pct = (level * 100 / scale).coerceIn(0, 100)
        val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        val isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL
        onBatteryChanged(pct, isCharging)
    }

    fun setEnabled(id: String, enabled: Boolean) {
        val probe = probes[id] ?: return
        if (id == "audio") {
            settings.audioEnabled = enabled
        } else {
            settings.setProbeEnabled(id, enabled)
        }
        if (enabled) {
            if (!isLowBatterySensitive(probe)) probe.start()
        } else {
            probe.stop()
        }
    }

    fun statuses(): List<ProbeStatus> = probes.values.map {
        it.status(isEnabled(it.id))
    }

    fun manifestSensors(): List<SensorCapability> = probes.values.flatMap { probe ->
        probe.capabilities.map { capability ->
            SensorCapability.newBuilder()
                .setCapability(capability.name)
                .setSampleHz(capability.sampleHz)
                .setOnDeviceModel(capability.onDeviceModel)
                .build()
        }
    }

    /** 吸收 AWARE 的低电量策略：只暂停 batterySensitive 探针，充电或回血后恢复。 */
    fun onBatteryChanged(pct: Int, isCharging: Boolean) {
        batteryPct = pct
        charging = isCharging
        val floor = settings.batteryFloorPct
        if (!isCharging && pct <= floor) {
            probes.values.forEach { it.pauseForBattery() }
        } else {
            probes.values.forEach {
                if (isEnabled(it.id)) {
                    if (it.pausedByPolicy) it.resumeFromBattery() else it.start()
                }
            }
        }
    }

    /**
     * ConfigUpdate：probe.<id>.enabled / probe.<id>.interval_ms / battery_floor_pct
     * 与 AWARE 的服务端传感器配置对应。
     */
    fun applyConfig(kv: Map<String, String>): Map<String, String> {
        val applied = LinkedHashMap<String, String>()
        for ((key, raw) in kv) {
            when {
                key == "battery_floor_pct" -> {
                    raw.toIntOrNull()?.let {
                        settings.batteryFloorPct = it
                        applied[key] = settings.batteryFloorPct.toString()
                        onBatteryChanged(batteryPct, charging)
                    }
                }
                key.startsWith("probe.") && key.endsWith(".enabled") -> {
                    val id = key.removePrefix("probe.").removeSuffix(".enabled")
                    if (probes.containsKey(id)) {
                        val enabled = when (raw.lowercase()) {
                            "1", "true", "on", "yes" -> true
                            "0", "false", "off", "no" -> false
                            else -> null
                        }
                        if (enabled == null) {
                            applied[key] = "ignored_invalid"
                        } else if (id == "audio" && enabled) {
                            // MED-5：远端只能关闭麦克风采集，开启必须由本地用户操作并重新征得同意。
                            applied[key] = "ignored_remote_enable"
                            Log.w(TAG, "remote audio enable rejected")
                        } else {
                            setEnabled(id, enabled)
                            applied[key] = enabled.toString()
                        }
                    }
                }
                key.startsWith("probe.") && key.endsWith(".interval_ms") -> {
                    val id = key.removePrefix("probe.").removeSuffix(".interval_ms")
                    if (probes.containsKey(id)) {
                        raw.toLongOrNull()?.let {
                            settings.setProbeIntervalMs(id, it)
                            applied[key] = settings.probeIntervalMs(id, it).toString()
                        }
                    }
                }
            }
        }
        if (applied.isNotEmpty()) {
            Log.i(TAG, "probe config applied: $applied")
            // MED-6：配置变更作为普通事件上行，服务端 ingest 会并入 audit_log。
            applied.forEach { (key, value) ->
                val probeId = key.removePrefix("probe.").substringBefore('.')
                pipeline.emit(
                    "sys.probe_config",
                    mapOf("probe" to probeId, "key" to key, "value" to value),
                )
            }
            pipeline.flushAsync()
        }
        return applied
    }

    companion object {
        private const val TAG = "ProbeManager"
    }
}
