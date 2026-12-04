package com.vc.companion

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build

class CompanionApp : Application() {
    override fun onCreate() {
        super.onCreate()
        instance = this
        AppGraph.init(this)
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel("companion", getString(R.string.channel_companion), NotificationManager.IMPORTANCE_HIGH)
        )
        manager.createNotificationChannel(
            NotificationChannel("service", getString(R.string.channel_service), NotificationManager.IMPORTANCE_LOW)
        )
    }

    companion object {
        lateinit var instance: CompanionApp
            private set
    }
}
