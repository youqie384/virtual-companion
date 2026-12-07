package com.vc.companion.service

import android.Manifest
import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.BatteryManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.vc.companion.AppGraph
import com.vc.companion.MainActivity
import com.vc.companion.R
import com.vc.companion.executor.IntentExecutor
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.port.MqttPort
import com.vc.companion.probe.ProbeManager
import com.vc.companion.probe.probes.AudioProbe
import com.vc.companion.probe.probes.EnvProbe
import com.vc.companion.probe.probes.MotionProbe
import com.vc.companion.probe.probes.NotificationProbe
import com.vc.companion.probe.probes.ScreenProbe
import com.vc.companion.probe.probes.UsageProbe
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class CompanionService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var port: MqttPort? = null
    private var executor: IntentExecutor? = null
    private var pipeline: EventPipeline? = null
    private var probeManager: ProbeManager? = null
    private var loops = mutableListOf<Job>()

    override fun onCreate() {
        super.onCreate()
        AppGraph.init(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_RECONNECT -> {
                startForegroundCompat()
                ensureStarted()
                port?.reconnectNow()
                return START_STICKY
            }
            ACTION_REFRESH_FGS -> {
                startForegroundCompat()
                ensureStarted()
                probeManager?.setEnabled("audio", AppGraph.settings.audioEnabled)
                probeManager?.startAll()
                return START_STICKY
            }
            else -> {
                startForegroundCompat()
                ensureStarted()
                return START_STICKY
            }
        }
    }

    private fun ensureStarted() {
        if (port != null) return
        val settings = AppGraph.settings
        if (!settings.paired) {
            stopSelf()
            return
        }
        val built = EventPipeline(AppGraph.db, settings.accountId.orEmpty(), settings.deviceId)
        pipeline = built
        AppGraph.pipeline = built

        // AWARE 式注册表：探针自描述，能力清单与配置都从这里派生
        val manager = ProbeManager(this, built, settings)
        manager.register(UsageProbe(this, built, settings))
        manager.register(ScreenProbe(this, built))
        manager.register(EnvProbe(this, built, settings) { pct, charging ->
            manager.onBatteryChanged(pct, charging)
        })
        manager.register(MotionProbe(this, built, settings))
        manager.register(NotificationProbe(this, built))
        manager.register(AudioProbe(this, built, settings))
        probeManager = manager
        AppGraph.probes = manager
        // MED-2：采集不依赖 MQTT 是否连通；断网期间先写本地缓冲。
        manager.startBatteryWatch()
        manager.startAll()

        val mqtt = MqttPort(settings, AppGraph.db, built) { manager.manifestSensors() }
        mqtt.configHandler = { manager.applyConfig(it) }
        val intentExecutor = IntentExecutor(this, mqtt)
        mqtt.intentHandler = { intent, msgId -> intentExecutor.execute(intent, msgId) }
        mqtt.connectionListener = { connected -> updateNotification(connected) }
        mqtt.onConnected = {
            mqtt.enqueueManifest()
            built.flushAsync()
            mqtt.flushAsync()
            scope.launch {
                delay(800)
                mqtt.enqueueHeartbeat(batteryPct(), runCatching { AppGraph.db.outbox().count() }.getOrDefault(0))
                mqtt.flushAsync()
            }
            manager.startAll()
        }
        port = mqtt
        executor = intentExecutor
        AppGraph.mqtt = mqtt
        mqtt.connect()
        loops += scope.launch {
            while (isActive) {
                delay(15_000)
                runCatching { built.flush() }
                mqtt.ensureConnected()
                runCatching { mqtt.flush() }
            }
        }
        loops += scope.launch {
            while (isActive) {
                delay(10 * 60_000)
                mqtt.enqueueHeartbeat(
                    batteryPct(),
                    runCatching { AppGraph.db.outbox().count() }.getOrDefault(0),
                )
                mqtt.flushAsync()
            }
        }
    }

    private fun batteryPct(): Int {
        val manager = getSystemService(BatteryManager::class.java)
        val pct = manager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        return if (pct in 0..100) pct else 50
    }

    private fun buildNotification(connected: Boolean): Notification {
        val open = PendingIntent.getActivity(
            this, 1, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, "service")
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(if (connected) "已连接，正在后台运行" else "正在连接服务…")
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(open)
            .build()
    }

    private fun startForegroundCompat() {
        val notification = buildNotification(false)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            var types = ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            val audioGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            if (AppGraph.settings.audioEnabled && audioGranted) {
                types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            }
            startForeground(NOTIFICATION_ID, notification, types)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun updateNotification(connected: Boolean) {
        runCatching {
            val manager = getSystemService(android.app.NotificationManager::class.java)
            manager.notify(NOTIFICATION_ID, buildNotification(connected))
        }
    }

    override fun onDestroy() {
        probeManager?.stopAll()
        probeManager = null
        AppGraph.probes = null
        executor?.shutdown()
        executor = null
        loops.forEach { it.cancel() }
        loops.clear()
        port?.disconnect()
        port = null
        AppGraph.mqtt = null
        AppGraph.pipeline = null
        pipeline?.close()
        pipeline = null
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val NOTIFICATION_ID = 42
        const val ACTION_START = "com.vc.companion.START"
        const val ACTION_STOP = "com.vc.companion.STOP"
        const val ACTION_RECONNECT = "com.vc.companion.RECONNECT"
        const val ACTION_REFRESH_FGS = "com.vc.companion.REFRESH_FGS"

        fun start(context: Context) {
            val intent = Intent(context, CompanionService::class.java).setAction(ACTION_START)
            ContextCompat.startForegroundService(context, intent)
        }

        fun reconnect(context: Context) {
            val intent = Intent(context, CompanionService::class.java).setAction(ACTION_RECONNECT)
            ContextCompat.startForegroundService(context, intent)
        }

        fun refreshForeground(context: Context) {
            val intent = Intent(context, CompanionService::class.java).setAction(ACTION_REFRESH_FGS)
            ContextCompat.startForegroundService(context, intent)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, CompanionService::class.java))
        }
    }
}
