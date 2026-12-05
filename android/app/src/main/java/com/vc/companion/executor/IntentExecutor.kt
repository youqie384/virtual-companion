package com.vc.companion.executor

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.speech.tts.TextToSpeech
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import com.vc.companion.MainActivity
import com.vc.companion.R
import com.vc.companion.core.ClockSync
import com.vc.companion.port.MqttPort
import com.vc.companion.port.v1.Feedback
import com.vc.companion.port.v1.Intent as PortIntent
import java.util.Locale

class IntentExecutor(
    private val context: Context,
    private val port: MqttPort,
) {
    private val seen = mutableSetOf<String>()
    private var tts: TextToSpeech? = null

    fun execute(intent: PortIntent, msgId: String) {
        if (intent.expiresAtMs > 0 && intent.expiresAtMs < ClockSync.nowMs()) return
        synchronized(seen) {
            if (!seen.add(msgId)) return
            if (seen.size > 200) seen.clear()
        }
        when (intent.kind) {
            PortIntent.IntentKind.SPEAK -> {
                speak(intent.text)
                notify(intent, msgId)
            }
            PortIntent.IntentKind.HINT -> {
                Toast.makeText(context, intent.text, Toast.LENGTH_LONG).show()
                notify(intent, msgId, silent = true)
            }
            PortIntent.IntentKind.ASK -> notify(intent, msgId, ask = true)
            PortIntent.IntentKind.ACT -> notify(intent, msgId, draft = true)
            else -> notify(intent, msgId)
        }
    }

    private fun speak(text: String) {
        val engine = tts ?: TextToSpeech(context) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.SIMPLIFIED_CHINESE
                tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "intent")
            }
        }.also { tts = it }
        if (engine.isSpeaking) engine.stop()
        engine.language = Locale.SIMPLIFIED_CHINESE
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

        fun actionPending(action: String, extraText: String? = null): PendingIntent {
            val target = Intent(context, IntentActionReceiver::class.java).apply {
                this.action = action
                putExtra(IntentActionReceiver.EXTRA_INTENT_ID, msgId)
                extraText?.let { putExtra(IntentActionReceiver.EXTRA_TEXT, it) }
            }
            return PendingIntent.getBroadcast(
                context, notificationId * 31 + action.hashCode(), target,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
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
                    draft && intent.action.startsWith("ui.") -> "她想操作你的手机"
                    draft && intent.action.isNotBlank() -> "她起草了一个待办"
                    draft -> "她起草了一份"
                    else -> "她"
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
                    .setLabel("回复她")
                    .build()
                val replyAction = NotificationCompat.Action.Builder(
                    R.drawable.ic_notification, "回复",
                    actionPending(IntentActionReceiver.ACTION_REPLIED),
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
        tts?.shutdown()
        tts = null
    }
}
