package com.vc.companion.executor

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import com.vc.companion.AppGraph
import com.vc.companion.port.v1.Feedback
import com.vc.companion.sensors.CompanionAccessibilityService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

class IntentActionReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val intentId = intent.getStringExtra(EXTRA_INTENT_ID) ?: return
        NotificationManagerCompat.from(context).cancel(intentId.hashCode())
        val mqtt = AppGraph.mqtt
        when (intent.action) {
            ACTION_OPENED -> mqtt?.sendFeedback(intentId, Feedback.Reaction.OPENED)
            ACTION_DISMISSED -> mqtt?.sendFeedback(intentId, Feedback.Reaction.DISMISSED)
            ACTION_COMPLAINED -> {
                mqtt?.sendFeedback(intentId, Feedback.Reaction.COMPLAINED, "用户明确拒绝")
                Toast.makeText(context, "好，今天不打扰了", Toast.LENGTH_SHORT).show()
            }
            ACTION_REPLIED -> {
                val text = RemoteInput.getResultsFromIntent(intent)
                    ?.getCharSequence(KEY_REPLY)?.toString().orEmpty()
                if (text.isBlank()) return
                mqtt?.sendFeedback(intentId, Feedback.Reaction.REPLIED, text.take(200))
                val pending = goAsync()
                CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                    runCatching { AppGraph.api.chat(text) }
                    pending.finish()
                }
                Toast.makeText(context, "已转达", Toast.LENGTH_SHORT).show()
            }
            ACTION_CONFIRM_DRAFT -> {
                val action = intent.getStringExtra(EXTRA_DRAFT_ACTION).orEmpty()
                val payload = intent.getStringExtra(EXTRA_DRAFT_PAYLOAD).orEmpty()
                if (action.isBlank()) return
                val pending = goAsync()
                CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                    val response = runCatching {
                        AppGraph.api.confirmDraft(action, payload, intentId)
                    }.getOrNull()
                    val execute = response?.optJSONObject("execute")
                    var message = if (response != null) "已按草稿创建" else "确认失败，请检查是否重新配对"
                    var ok = response != null
                    if (execute != null) {
                        val actionName = execute.optString("action")
                        val actionPayload = execute.optJSONObject("payload")?.toString() ?: "{}"
                        ok = CompanionAccessibilityService.isConnected() &&
                            CompanionAccessibilityService.execute(actionName, actionPayload)
                        message = when {
                            !CompanionAccessibilityService.isConnected() -> "请先在设置页开启无障碍权限"
                            ok -> "已执行：$actionName"
                            else -> "操作失败或被安全规则拦截"
                        }
                    }
                    if (ok) {
                        mqtt?.sendFeedback(
                            intentId, Feedback.Reaction.REPLIED,
                            if (execute != null) "ui_ok" else "draft_confirmed",
                        )
                    }
                    Handler(Looper.getMainLooper()).post {
                        Toast.makeText(context, message, Toast.LENGTH_SHORT).show()
                    }
                    pending.finish()
                }
            }
            ACTION_CANCEL_DRAFT -> {
                val pending = goAsync()
                CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                    val ok = runCatching { AppGraph.api.cancelDraft(intentId) }.isSuccess
                    mqtt?.sendFeedback(intentId, Feedback.Reaction.DISMISSED)
                    Handler(Looper.getMainLooper()).post {
                        Toast.makeText(
                            context,
                            if (ok) "已取消草稿" else "取消失败，请检查是否重新配对",
                            Toast.LENGTH_SHORT,
                        ).show()
                    }
                    pending.finish()
                }
            }
        }
    }

    companion object {
        const val EXTRA_INTENT_ID = "intent_id"
        const val EXTRA_TEXT = "text"
        const val EXTRA_DRAFT_ACTION = "draft_action"
        const val EXTRA_DRAFT_PAYLOAD = "draft_payload"
        const val KEY_REPLY = "reply"
        const val ACTION_OPENED = "com.vc.companion.OPENED"
        const val ACTION_DISMISSED = "com.vc.companion.DISMISSED"
        const val ACTION_COMPLAINED = "com.vc.companion.COMPLAINED"
        const val ACTION_REPLIED = "com.vc.companion.REPLIED"
        const val ACTION_CONFIRM_DRAFT = "com.vc.companion.CONFIRM_DRAFT"
        const val ACTION_CANCEL_DRAFT = "com.vc.companion.CANCEL_DRAFT"
    }
}
