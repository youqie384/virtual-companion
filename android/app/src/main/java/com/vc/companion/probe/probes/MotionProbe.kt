package com.vc.companion.probe.probes

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Build
import androidx.core.content.ContextCompat
import com.google.android.gms.location.ActivityRecognition
import com.google.android.gms.location.ActivityRecognitionResult
import com.google.android.gms.location.DetectedActivity
import com.vc.companion.core.SettingsStore
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.probe.ProbeCapability
import com.vc.companion.probe.SensorProbe
import com.vc.companion.sensors.ActivityReceiver
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlin.math.sqrt

class MotionProbe(
    context: Context,
    pipeline: EventPipeline,
    private val settings: SettingsStore,
) : SensorProbe(context, pipeline) {

    override val id = "motion"
    override val description = "活动识别 / 计步 / 加速度兜底"
    override val capabilities = listOf(
        ProbeCapability("motion.activity"),
        ProbeCapability("motion.step"),
    )
    override val batterySensitive = true

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val sensorManager = context.getSystemService(SensorManager::class.java)
    private var job: Job? = null
    private var activityRequested = false
    private var lastStep = -1f
    private var lastEmittedStep = -1f
    private val magnitudes = ArrayDeque<Float>()

    private val stepListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            if (event.sensor.type == Sensor.TYPE_STEP_COUNTER) {
                val value = event.values.firstOrNull() ?: return
                lastStep = value
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
    }

    private val accelerometerListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            val magnitude = sqrt(
                event.values[0] * event.values[0] +
                    event.values[1] * event.values[1] +
                    event.values[2] * event.values[2]
            )
            synchronized(magnitudes) {
                magnitudes.addLast(magnitude)
                while (magnitudes.size > 300) magnitudes.removeFirst()
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
    }

    override fun onStart() {
        sensorManager.getDefaultSensor(Sensor.TYPE_STEP_COUNTER)?.let {
            sensorManager.registerListener(stepListener, it, SensorManager.SENSOR_DELAY_NORMAL)
        }
        val arGranted = ContextCompat.checkSelfPermission(
            context, Manifest.permission.ACTIVITY_RECOGNITION
        ) == PackageManager.PERMISSION_GRANTED
        if (arGranted) {
            requestActivityRecognition()
        } else {
            sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)?.let {
                sensorManager.registerListener(accelerometerListener, it, SensorManager.SENSOR_DELAY_NORMAL)
            }
            emitFallbackActivity()
        }
        job = scope.launch {
            while (isActive) {
                delay(settings.probeIntervalMs(id, 60_000))
                if (!activityRequested) emitFallbackActivity()
                emitSteps()
            }
        }
    }

    private fun requestActivityRecognition() {
        if (activityRequested) return
        val granted = ContextCompat.checkSelfPermission(
            context, Manifest.permission.ACTIVITY_RECOGNITION
        ) == PackageManager.PERMISSION_GRANTED
        if (granted) {
            runCatching {
                ActivityRecognition.getClient(context)
                    .requestActivityUpdates(settings.probeIntervalMs(id, 60_000), pendingIntent())
                activityRequested = true
            }.onFailure { markError(it) }
        }
    }

    private fun pendingIntent(): PendingIntent {
        val intent = Intent(context, ActivityReceiver::class.java).setAction(ActivityReceiver.ACTION)
        val mutability = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            PendingIntent.FLAG_MUTABLE
        } else {
            PendingIntent.FLAG_IMMUTABLE
        }
        return PendingIntent.getBroadcast(
            context,
            100,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or mutability,
        )
    }

    fun onActivityResult(result: ActivityRecognitionResult) {
        val activity = result.mostProbableActivity
        val name = when (activity.type) {
            DetectedActivity.STILL -> "still"
            DetectedActivity.WALKING -> "walking"
            DetectedActivity.RUNNING -> "running"
            DetectedActivity.ON_BICYCLE -> "cycling"
            DetectedActivity.IN_VEHICLE -> "vehicle"
            else -> "unknown"
        }
        if (name != "unknown") {
            emit(
                "motion.activity",
                mapOf("activity" to name, "confidence" to (activity.confidence / 100.0).toString()),
                confidence = (activity.confidence / 100.0f).coerceIn(0f, 1f),
            )
        }
    }

    private fun emitFallbackActivity() {
        val snapshot = synchronized(magnitudes) { magnitudes.toList() }
        if (snapshot.size < 20) return
        val mean = snapshot.average()
        val variance = snapshot.sumOf { (it - mean) * (it - mean) } / snapshot.size
        val deviation = sqrt(variance)
        val label = when {
            deviation < 0.08 -> "still"
            deviation < 0.9 -> "walking"
            else -> "active"
        }
        val confidence = (1.0 / (1.0 + deviation)).coerceIn(0.3, 0.95)
        emit(
            "motion.activity",
            mapOf("activity" to label, "confidence" to "%.2f".format(confidence)),
            confidence = confidence.toFloat(),
        )
    }

    private fun emitSteps() {
        val current = lastStep
        if (current < 0) return
        val delta = if (lastEmittedStep < 0) 0f else (current - lastEmittedStep).coerceAtLeast(0f)
        lastEmittedStep = current
        if (delta > 0) emit("motion.step", mapOf("count" to delta.toInt().toString()))
    }

    override fun onStop() {
        job?.cancel()
        job = null
        sensorManager.unregisterListener(stepListener)
        sensorManager.unregisterListener(accelerometerListener)
        if (activityRequested) {
            runCatching {
                ActivityRecognition.getClient(context).removeActivityUpdates(pendingIntent())
            }
            activityRequested = false
        }
    }
}
