package com.vc.companion.executor

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import com.vc.companion.AppGraph
import com.vc.companion.MainActivity
import com.vc.companion.R
import com.vc.companion.core.ClockSync
import com.vc.companion.port.MqttPort
import com.vc.companion.port.v1.Feedback
import com.vc.companion.port.v1.Intent as PortIntent
import com.vc.companion.sensors.CompanionAccessibilityService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.util.Locale

class IntentExecutor(
    private val context: Context,
    private val port: MqttPort,
) {
    private val seen = mutableSetOf<String>()
    private val mainHandler = Handler(Looper.getMainLooper())
    private var tts: TextToSpeech? = null
    @Volatile
    private var ttsReady = false
    @Volatile
    private var pendingSpeak: String? = null
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    fun execute(intent: PortIntent, msgId: String) {
        if (intent.expiresAtMs > 0 && intent.expiresAtMs < ClockSync.nowMs()) return
        synchronized(seen) {
            if (!seen.add(msgId)) return
            if (seen.size > 200) seen.clear()
        }
        if (intent.kind == PortIntent.IntentKind.ACT &&
            intent.action.startsWith("ui.") &&
            AppGraph.settings.highPrivilegeActive()
        ) {
            autoExecute(intent, msgId)
            return
        }
        when (intent.kind) {
            PortIntent.IntentKind.SPEAK -> {
                speak(intent.text)
                notify(intent, msgId)
            }
            PortIntent.IntentKind.HINT -> {
                mainHandler.post {
                    Toast.makeText(context, intent.text, Toast.LENGTH_LONG).show()
                }
                notify(intent, msgId, silent = true)
            }
            PortIntent.IntentKind.ASK -> notify(intent, msgId, ask = true)
            PortIntent.IntentKind.ACT -> notify(intent, msgId, draft = true)
            else -> notify(intent, msgId)
        }
    }

    private fun autoExecute(intent: PortIntent, msgId: String) {
        scope.launch {
            val response = runCatching {
                AppGraph.api.confirmDraft(intent.action, intent.actionJson, msgId, auto = true)
            }.getOrNull()
            val execute = response?.optJSONObject("execute")
            val ok = execute != null &&
                CompanionAccessibilityService.isConnected() &&
                CompanionAccessibilityService.execute(
                    execute.optString("action"),
                    execute.optJSONObject("payload")?.toString() ?: "{}",
                )
            port.sendFeedback(
                msgId,
                Feedback.Reaction.REPLIED,
                if (ok) "ui_auto_ok" else "ui_auto_failed",
            )
            android.os.Handler(android.os.Looper.getMainLooper()).post {
                Toast.makeText(
                    context,
                    if (ok) "高权限模式已自动执行：${intent.text}"
                    else "高权限执行失败或被安全规则拦截",
                    Toast.LENGTH_SHORT,
                ).show()
            }
        }
    }

    private fun speak(text: String) {
        mainHandler.post {
            val engine = tts
            if (engine == null) {
                pendingSpeak = text
                tts = TextToSpeech(context) { status ->
                    if (status == TextToSpeech.SUCCESS) {
                        ttsReady = true
                        tts?.language = Locale.SIMPLIFIED_CHINESE
                        val queued = pendingSpeak
                        pendingSpeak = null
                        if (!queued.isNullOrBlank()) {
                            tts?.speak(queued, TextToSpeech.QUEUE_FLUSH, null, "intent")
                        }
                    }
                }
            } else if (ttsReady) {
                if (engine.isSpeaking) engine.stop()
                engine.language = Locale.SIMPLIFIED_CHINESE
                engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, "intent")
            } else {
                pendingSpeak = text
            }
        }
    }

    private fun notify(
        intent: PortIntent,
        msgId: String,
        silent: Boolean = false,
        ask: Boolean = false,
        draft: Boolean = false,
    ) {
        val notificationId = msgId.hashCode()
        val openIntent = Intent(context, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
            putExtra(IntentActionReceiver.EXTRA_INTENT_ID, msgId)
        }
        val openPending = PendingIntent.getActivity(
            context, notificationId, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        fun actionPending(action: String, extraText: String? = null, mutable: Boolean = false): PendingIntent {
            val target = Intent(context, IntentActionReceiver::class.java).apply {
                this.action = action
                putExtra(IntentActionReceiver.EXTRA_INTENT_ID, msgId)
                extraText?.let { putExtra(IntentActionReceiver.EXTRA_TEXT, it) }
            }
            val mutability = if (mutable && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                PendingIntent.FLAG_MUTABLE
            } else {
                PendingIntent.FLAG_IMMUTABLE
            }
            return PendingIntent.getBroadcast(
                context, notificationId * 31 + action.hashCode(), target,
                PendingIntent.FLAG_UPDATE_CURRENT or mutability,
            )
        }

        fun draftPending(): PendingIntent {
            val target = Intent(context, IntentActionReceiver::class.java).apply {
                action = IntentActionReceiver.ACTION_CONFIRM_DRAFT
                putExtra(IntentActionReceiver.EXTRA_INTENT_ID, msgId)
                putExtra(IntentActionReceiver.EXTRA_DRAFT_ACTION, intent.action)
                putExtra(IntentActionReceiver.EXTRA_DRAFT_PAYLOAD, intent.actionJson)
            }
            return PendingIntent.getBroadcast(
                context, notificationId * 31 + 7, target,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }

        fun cancelPending(): PendingIntent {
            val target = Intent(context, IntentActionReceiver::class.java).apply {
                action = IntentActionReceiver.ACTION_CANCEL_DRAFT
                putExtra(IntentActionReceiver.EXTRA_INTENT_ID, msgId)
            }
            return PendingIntent.getBroadcast(
                context, notificationId * 31 + 8, target,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }

        val builder = NotificationCompat.Builder(context, "companion")
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(
                when {
                    draft && intent.action.startsWith("ui.") -> "操作确认"
                    draft && intent.action.isNotBlank() -> "待办草稿"
                    draft -> "待确认草稿"
                    else -> "智能伙伴"
                }
            )
            .setContentText(intent.text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(intent.text))
            .setContentIntent(openPending)
            .setAutoCancel(true)
            .setPriority(if (silent) NotificationCompat.PRIORITY_LOW else NotificationCompat.PRIORITY_HIGH)
            .setSilent(silent)
            .setDeleteIntent(actionPending(IntentActionReceiver.ACTION_DISMISSED))

        if (draft) {
            if (intent.action.isNotBlank()) {
                builder.addAction(
                    NotificationCompat.Action.Builder(
                        R.drawable.ic_notification, "确认执行", draftPending(),
                    ).build()
                )
            }
            builder.addAction(
                NotificationCompat.Action.Builder(
                    R.drawable.ic_notification, "先不用",
                    cancelPending(),
                ).build()
            )
        } else {
            if (ask) {
                val remoteInput = RemoteInput.Builder(IntentActionReceiver.KEY_REPLY)
                    .setLabel("回复消息")
                    .build()
                val replyAction = NotificationCompat.Action.Builder(
                    R.drawable.ic_notification, "回复",
                    actionPending(IntentActionReceiver.ACTION_REPLIED, mutable = true),
                ).addRemoteInput(remoteInput).build()
                builder.addAction(replyAction)
            }
            builder.addAction(
                NotificationCompat.Action.Builder(
                    R.drawable.ic_notification, "记下了",
                    actionPending(IntentActionReceiver.ACTION_OPENED),
                ).build()
            )
            builder.addAction(
                NotificationCompat.Action.Builder(
                    R.drawable.ic_notification, "别说了",
                    actionPending(IntentActionReceiver.ACTION_COMPLAINED),
                ).build()
            )
        }

        runCatching {
            NotificationManagerCompat.from(context).notify(notificationId, builder.build())
        }
    }

    fun shutdown() {
        scope.cancel()
        ttsReady = false
        pendingSpeak = null
        mainHandler.post {
            tts?.shutdown()
            tts = null
        }
    }
}
