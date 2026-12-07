package com.vc.companion.probe.probes

import android.app.Notification
import android.app.Person
import android.content.Context
import android.os.Build
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationManagerCompat
import com.vc.companion.AppGraph
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.probe.ProbeCapability
import com.vc.companion.probe.SensorProbe
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

class NotificationProbe(
    context: Context,
    pipeline: EventPipeline,
) : SensorProbe(context, pipeline) {

    override val id = "notif"
    override val description = "通知元数据（不读取正文）"
    override val capabilities = listOf(ProbeCapability("notif.meta"))

    override fun canRun(): Boolean {
        val enabled = NotificationManagerCompat.getEnabledListenerPackages(context)
            .contains(context.packageName)
        if (!enabled) lastError = "未开启通知使用权"
        return enabled
    }

    override fun onStart() = Unit
    override fun onStop() = Unit

    /** 由 NotificationListenerService 把事件交给探针，探针只负责事件化。 */
    fun onNotification(sbn: StatusBarNotification) {
        if (!running || pausedByPolicy) return
        if (sbn.packageName == context.packageName) return
        val notification = sbn.notification
        if (notification.flags and Notification.FLAG_ONGOING_EVENT != 0) return

        val attrs = mutableMapOf("app" to sbn.packageName)
        attrs["priority"] = when (notification.priority) {
            Notification.PRIORITY_HIGH, Notification.PRIORITY_MAX -> "high"
            Notification.PRIORITY_LOW, Notification.PRIORITY_MIN -> "low"
            else -> "normal"
        }
        senderIdentity(notification)?.let { sender ->
            hmac(sender)?.let { attrs["sender_hmac"] = it }
        }
        emit("notif.meta", attrs)
    }

    private fun senderIdentity(notification: Notification): String? {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            @Suppress("DEPRECATION")
            val peopleList = notification.extras.getParcelableArrayList<Person>(Notification.EXTRA_PEOPLE_LIST)
            val firstPerson = peopleList?.firstOrNull()?.name?.toString()
            if (!firstPerson.isNullOrBlank()) return firstPerson
        }
        // 只把标题当作发送者标识，不读取正文；无 sender 时宁可不发。
        val title = notification.extras.getCharSequence(Notification.EXTRA_TITLE)
        return title?.toString()?.takeIf { it.isNotBlank() }
    }

    private fun hmac(value: String): String? {
        val keyB64 = AppGraph.settings.hmacKeyB64 ?: return null
        return runCatching {
            val key = android.util.Base64.decode(keyB64, android.util.Base64.DEFAULT)
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(key, "HmacSHA256"))
            mac.doFinal(value.toByteArray()).joinToString("") { "%02x".format(it) }.take(16)
        }.getOrNull()
    }
}
