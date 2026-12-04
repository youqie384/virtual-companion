package com.vc.companion.probe.probes

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.PowerManager
import androidx.core.content.ContextCompat
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.probe.ProbeCapability
import com.vc.companion.probe.SensorProbe

class ScreenProbe(
    context: Context,
    pipeline: EventPipeline,
) : SensorProbe(context, pipeline) {

    override val id = "screen"
    override val description = "亮屏 / 解锁 / 熄屏"
    override val capabilities = listOf(ProbeCapability("sys.screen"))

    private var screenOnAt = 0L

    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val now = System.currentTimeMillis()
            when (intent.action) {
                Intent.ACTION_SCREEN_ON -> {
                    screenOnAt = now
                    emit("sys.screen", mapOf("on" to "true", "unlocked_ms" to "0"))
                }
                Intent.ACTION_SCREEN_OFF ->
                    emit("sys.screen", mapOf("on" to "false", "unlocked_ms" to "0"))

                Intent.ACTION_USER_PRESENT ->
                    emit(
                        "sys.screen",
                        mapOf("on" to "true", "unlocked_ms" to (now - screenOnAt).coerceAtLeast(0).toString()),
                    )
            }
        }
    }

    override fun onStart() {
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(Intent.ACTION_USER_PRESENT)
        }
        ContextCompat.registerReceiver(context, receiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED)
        val power = context.getSystemService(PowerManager::class.java)
        emit("sys.screen", mapOf("on" to if (power.isInteractive) "true" else "false"))
    }

    override fun onStop() {
        runCatching { context.unregisterReceiver(receiver) }
    }
}
