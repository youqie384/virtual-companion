package com.vc.companion.probe.probes

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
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
import kotlin.math.log10
import kotlin.math.sqrt

/**
 * 只产出能量包络，不上传音频。Silero VAD 尚未内置；模拟器无麦克风时静默降级。
 */
class AudioProbe(
    context: Context,
    pipeline: EventPipeline,
    private val settings: SettingsStore,
) : SensorProbe(context, pipeline) {

    override val id = "audio"
    override val description = "音频能量包络（可选）"
    override val capabilities = listOf(
        ProbeCapability("audio.energy", sampleHz = 0, onDeviceModel = true)
    )
    override val batterySensitive = true
    override val requiredPermissions = listOf(Manifest.permission.RECORD_AUDIO)

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null

    override fun canRun(): Boolean {
        if (!settings.audioEnabled) {
            lastError = "未在设置中开启音频探针"
            return false
        }
        return super.canRun()
    }

    override fun onStart() {
        val interval = settings.probeIntervalMs(id, 5_000)
        job = scope.launch {
            try {
                while (isActive) {
                    val active = open()
                    if (active == null) {
                        delay(30_000)
                        continue
                    }
                    try {
                        val buffer = ShortArray(1600) // 100ms @16k
                        val read = active.read(buffer, 0, buffer.size)
                        if (read > 0) {
                            var sum = 0.0
                            for (index in 0 until read) {
                                val value = buffer[index].toDouble()
                                sum += value * value
                            }
                            val rms = sqrt(sum / read)
                            val db = if (rms <= 1e-6) -100.0 else 20 * log10(rms / 32768.0)
                            emit(
                                "audio.energy",
                                mapOf("db" to db.toInt().toString(), "window" to interval.toString()),
                                confidence = 0.6f,
                            )
                        }
                    } finally {
                        runCatching { active.stop() }
                        runCatching { active.release() }
                    }
                    delay(interval)
                }
            } catch (error: Exception) {
                markError(error)
                stop()
            }
        }
    }

    private fun open(): AudioRecord? {
        val minBuffer = AudioRecord.getMinBufferSize(
            16_000,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBuffer <= 0) return null
        val record = AudioRecord(
            MediaRecorder.AudioSource.MIC,
            16_000,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            maxOf(minBuffer, 16_000),
        )
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            return null
        }
        record.startRecording()
        return record
    }

    override fun onStop() {
        job?.cancel()
        job = null
    }
}
