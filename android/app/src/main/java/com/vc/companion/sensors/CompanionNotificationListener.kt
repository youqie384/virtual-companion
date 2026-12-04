package com.vc.companion.sensors

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.vc.companion.AppGraph
import com.vc.companion.probe.probes.NotificationProbe

class CompanionNotificationListener : NotificationListenerService() {

    private fun probe(): NotificationProbe? =
        AppGraph.probes?.get("notif") as? NotificationProbe

    override fun onListenerConnected() {
        // 绑定服务本身是探针的就绪信号；但用户关闭 notif 后不得因此重新开启。
        if (AppGraph.probes?.isEnabled("notif") == false) return
        probe()?.start()
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        probe()?.onNotification(sbn)
    }
}
