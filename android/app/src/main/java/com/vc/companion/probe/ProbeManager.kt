package com.vc.companion.probe

import android.content.Context
import android.util.Log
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

    fun register(probe: SensorProbe) {
        probes[probe.id] = probe
    }

    fun get(id: String): SensorProbe? = probes[id]

    fun isEnabled(id: String): Boolean =
        if (id == "audio") settings.audioEnabled else settings.probeEnabled(id)

    fun startAll() {
        probes.values.forEach { probe ->
            if (isEnabled(probe.id)) probe.start()
        }
    }

    fun stopAll() {
        probes.values.forEach { it.stop() }
    }

    fun setEnabled(id: String, enabled: Boolean) {
        val probe = probes[id] ?: return
        if (id == "audio") {
            settings.audioEnabled = enabled
        } else {
            settings.setProbeEnabled(id, enabled)
        }
        if (enabled) probe.start() else probe.stop()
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
                if (isEnabled(it.id)) it.resumeFromBattery()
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
                        applied[key] = it.toString()
                        onBatteryChanged(batteryPct, charging)
                    }
                }
                key.startsWith("probe.") && key.endsWith(".enabled") -> {
                    val id = key.removePrefix("probe.").removeSuffix(".enabled")
                    if (probes.containsKey(id)) {
                        val enabled = raw.lowercase() in setOf("1", "true", "on", "yes")
                        setEnabled(id, enabled)
                        applied[key] = enabled.toString()
                    }
                }
                key.startsWith("probe.") && key.endsWith(".interval_ms") -> {
                    val id = key.removePrefix("probe.").removeSuffix(".interval_ms")
                    if (probes.containsKey(id)) {
                        raw.toLongOrNull()?.let {
                            settings.setProbeIntervalMs(id, it)
                            applied[key] = it.toString()
                        }
                    }
                }
            }
        }
        if (applied.isNotEmpty()) Log.i(TAG, "probe config applied: $applied")
        return applied
    }

    companion object {
        private const val TAG = "ProbeManager"
    }
}
