package com.vc.companion.probe.probes

import android.app.AppOpsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.os.Build
import android.os.Process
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

class UsageProbe(
    context: Context,
    pipeline: EventPipeline,
    private val settings: SettingsStore,
) : SensorProbe(context, pipeline) {

    override val id = "usage"
    override val description = "前台应用与使用时长"
    override val capabilities = listOf(ProbeCapability("usage.app"))
    override val batterySensitive = true

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null
    private var lastQueryMs = 0L
    private var lastForegroundPkg: String? = null

    override fun canRun(): Boolean {
        if (!hasAccess()) {
            lastError = "未授予使用情况访问"
            return false
        }
        return true
    }

    override fun onStart() {
        job = scope.launch {
            while (isActive) {
                runCatching { collect() }.onFailure { markError(it) }
                delay(settings.probeIntervalMs(id, 60_000))
            }
        }
    }

    override fun onStop() {
        job?.cancel()
        job = null
    }

    private fun hasAccess(): Boolean {
        val appOps = context.getSystemService(AppOpsManager::class.java)
        val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            appOps.unsafeCheckOpNoThrow(
                AppOpsManager.OPSTR_GET_USAGE_STATS,
                Process.myUid(),
                context.packageName,
            )
        } else {
            @Suppress("DEPRECATION")
            appOps.checkOpNoThrow(
                AppOpsManager.OPSTR_GET_USAGE_STATS,
                Process.myUid(),
                context.packageName,
            )
        }
        return mode == AppOpsManager.MODE_ALLOWED
    }

    private fun collect() {
        val manager = context.getSystemService(UsageStatsManager::class.java)
        val interval = settings.probeIntervalMs(id, 60_000)
        val end = System.currentTimeMillis()
        val begin = if (lastQueryMs in (end - 6 * 3600_000L)..end) lastQueryMs else end - interval
        lastQueryMs = end
        val events = manager.queryEvents(begin, end)
        val durations = HashMap<String, Long>()
        val starts = HashMap<String, Long>()
        lastForegroundPkg?.let { starts[it] = begin }
        val event = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            val pkg = event.packageName ?: continue
            when (event.eventType) {
                UsageEvents.Event.ACTIVITY_RESUMED -> {
                    starts[pkg] = event.timeStamp
                    lastForegroundPkg = pkg
                }
                UsageEvents.Event.ACTIVITY_PAUSED -> {
                    val start = starts.remove(pkg)
                    if (start != null) {
                        durations[pkg] = (durations[pkg] ?: 0L) + (event.timeStamp - start).coerceAtLeast(0L)
                    }
                    if (lastForegroundPkg == pkg) lastForegroundPkg = null
                }
            }
        }
        starts.forEach { (pkg, start) ->
            durations[pkg] = (durations[pkg] ?: 0L) + (end - start).coerceAtLeast(0L)
        }
        durations.entries.sortedByDescending { it.value }.take(3).forEach { (pkg, ms) ->
            if (ms >= 1000) {
                emit("usage.app", mapOf("pkg" to pkg, "fg_ms" to ms.toString()))
            }
        }
    }
}
