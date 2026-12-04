package com.vc.companion.executor

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.widget.Toast
import androidx.core.app.RemoteInput
import com.vc.companion.AppGraph
import com.vc.companion.port.v1.Feedback
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

class IntentActionReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val intentId = intent.getStringExtra(EXTRA_INTENT_ID) ?: return
        val mqtt = AppGraph.mqtt ?: return
        when (intent.action) {
            ACTION_OPENED -> mqtt.sendFeedback(intentId, Feedback.Reaction.OPENED)
            ACTION_DISMISSED -> mqtt.sendFeedback(intentId, Feedback.Reaction.DISMISSED)
            ACTION_COMPLAINED -> {
                mqtt.sendFeedback(intentId, Feedback.Reaction.COMPLAINED, "用户明确拒绝")
                Toast.makeText(context, "好，今天不打扰了", Toast.LENGTH_SHORT).show()
            }
            ACTION_REPLIED -> {
                val text = RemoteInput.getResultsFromIntent(intent)
                    ?.getCharSequence(KEY_REPLY)?.toString().orEmpty()
                if (text.isBlank()) return
                mqtt.sendFeedback(intentId, Feedback.Reaction.REPLIED, text.take(200))
                val pending = goAsync()
                CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                    runCatching { AppGraph.api.chat(text) }
                    pending.finish()
                }
                Toast.makeText(context, "已转达", Toast.LENGTH_SHORT).show()
            }
        }
    }

    companion object {
        const val EXTRA_INTENT_ID = "intent_id"
        const val EXTRA_TEXT = "text"
        const val KEY_REPLY = "reply"
        const val ACTION_OPENED = "com.vc.companion.OPENED"
        const val ACTION_DISMISSED = "com.vc.companion.DISMISSED"
        const val ACTION_COMPLAINED = "com.vc.companion.COMPLAINED"
        const val ACTION_REPLIED = "com.vc.companion.REPLIED"
    }
}
