package com.vc.companion.probe

import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import com.vc.companion.pipeline.EventPipeline

data class ProbeCapability(
    val name: String,
    val sampleHz: Int = 0,
    val onDeviceModel: Boolean = false,
)

data class ProbeStatus(
    val id: String,
    val description: String,
    val capabilities: List<String>,
    val enabled: Boolean,
    val running: Boolean,
    val pausedByPolicy: Boolean,
    val lastEventMs: Long,
    val error: String?,
    val batterySensitive: Boolean,
)

/**
 * 吸收自 AWARE 的 probe 契约：探针自描述、由管理器统一启停/配置/健康状态，
 * 采集逻辑仍留在探针内部，避免把系统监听器塞进管理器。
 */
abstract class SensorProbe(
    protected val context: Context,
    protected val pipeline: EventPipeline,
) {
    abstract val id: String
    abstract val description: String
    abstract val capabilities: List<ProbeCapability>

    open val batterySensitive: Boolean = false
    open val requiredPermissions: List<String> = emptyList()

    @Volatile
    var running: Boolean = false
        private set

    @Volatile
    var pausedByPolicy: Boolean = false
        private set

    @Volatile
    var lastEventMs: Long = 0L
        private set

    @Volatile
    var lastError: String? = null
        protected set

    open fun canRun(): Boolean = requiredPermissions.all {
        ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED
    }

    fun start() {
        if (running) return
        if (!canRun()) {
            lastError = "权限或配置未满足"
            return
        }
        lastError = null
        pausedByPolicy = false
        running = true
        runCatching { onStart() }.onFailure {
            lastError = it.message ?: it.javaClass.simpleName
            running = false
        }
    }

    fun stop() {
        if (!running) return
        runCatching { onStop() }
        running = false
    }

    protected abstract fun onStart()
    protected abstract fun onStop()

    /** 轮询型探针的采样入口；事件驱动探针保持空实现。 */
    open fun sample() = Unit

    fun pauseForBattery() {
        if (running && batterySensitive) {
            stop()
            pausedByPolicy = true
        }
    }

    fun resumeFromBattery() {
        if (pausedByPolicy) {
            pausedByPolicy = false
            start()
        }
    }

    protected fun emit(
        type: String,
        attrs: Map<String, String>,
        durationMs: Long = 0,
        confidence: Float = 1f,
    ) {
        // 关闭或低电量暂停后，事件驱动探针仍可能收到系统回调；必须在这里守住。
        if (!running || pausedByPolicy) return
        pipeline.emit(type, attrs, durationMs, confidence)
        lastEventMs = System.currentTimeMillis()
    }

    protected fun markError(error: Throwable) {
        lastError = error.message ?: error.javaClass.simpleName
    }

    fun status(enabled: Boolean): ProbeStatus = ProbeStatus(
        id = id,
        description = description,
        capabilities = capabilities.map { it.name },
        enabled = enabled,
        running = running,
        pausedByPolicy = pausedByPolicy,
        lastEventMs = lastEventMs,
        error = lastError,
        batterySensitive = batterySensitive,
    )
}
