package com.vc.companion.probe.probes

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.BatteryManager
import androidx.core.content.ContextCompat
import com.vc.companion.core.SettingsStore
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.probe.ProbeCapability
import com.vc.companion.probe.SensorProbe
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlin.math.abs

class EnvProbe(
    context: Context,
    pipeline: EventPipeline,
    private val settings: SettingsStore,
    private val onBattery: (Int, Boolean) -> Unit,
) : SensorProbe(context, pipeline) {

    override val id = "env"
    override val description = "电量 / 充电 / 环境光"
    override val capabilities = listOf(
        ProbeCapability("power.battery"),
        ProbeCapability("env.light"),
    )

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val sensorManager = context.getSystemService(SensorManager::class.java)
    private var job: Job? = null
    private var lastLux: Float = -1f
    private var lastPct: Int = -1
    private var lastCharging: Boolean? = null

    private val batteryReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = emitBattery(intent)
    }

    private val lightListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            if (event.sensor.type == Sensor.TYPE_LIGHT) {
                lastLux = event.values.firstOrNull() ?: lastLux
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
    }

    override fun onStart() {
        ContextCompat.registerReceiver(
            context,
            batteryReceiver,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        sensorManager.getDefaultSensor(Sensor.TYPE_LIGHT)?.let {
            sensorManager.registerListener(lightListener, it, SensorManager.SENSOR_DELAY_NORMAL)
        }
        val sticky = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        if (sticky != null) emitBattery(sticky)
        job = scope.launch {
            var lastEmitted = -1f
            while (isActive) {
                val lux = lastLux
                if (lux >= 0 && (lastEmitted < 0 || abs(lux - lastEmitted) > 30f)) {
                    emit("env.light", mapOf("lux" to lux.toInt().toString()))
                    lastEmitted = lux
                }
                delay(settings.probeIntervalMs(id, 60_000))
            }
        }
    }

    private fun emitBattery(intent: Intent) {
        val manager = context.getSystemService(BatteryManager::class.java)
        val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, 50)
        val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100).coerceAtLeast(1)
        val pct = (level * 100 / scale).coerceIn(0, 100)
        val charging = manager.isCharging
        if (pct == lastPct && charging == lastCharging) return
        lastPct = pct
        lastCharging = charging
        emit("power.battery", mapOf("pct" to pct.toString(), "charging" to charging.toString()))
        onBattery(pct, charging)
    }

    override fun onStop() {
        job?.cancel()
        job = null
        runCatching { context.unregisterReceiver(batteryReceiver) }
        sensorManager.unregisterListener(lightListener)
    }
}
