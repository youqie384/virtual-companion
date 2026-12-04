package com.vc.companion.sensors

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.vc.companion.AppGraph
import com.vc.companion.probe.probes.NotificationProbe

class CompanionNotificationListener : NotificationListenerService() {

    private fun probe(): NotificationProbe? =
        AppGraph.probes?.get("notif") as? NotificationProbe

    override fun onListenerConnected() {
        // AWARE 式：绑定服务本身也是探针的就绪信号，权限满足后重新尝试启动
        probe()?.start()
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        probe()?.onNotification(sbn)
    }
}
