package com.vc.companion

import android.content.Context
import com.vc.companion.core.ApiClient
import com.vc.companion.core.SettingsStore
import com.vc.companion.data.BufferDb
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.port.MqttPort
import com.vc.companion.probe.ProbeManager

object AppGraph {
    lateinit var settings: SettingsStore
        private set
    lateinit var api: ApiClient
        private set
    lateinit var db: BufferDb
        private set

    @Volatile
    var pipeline: EventPipeline? = null
    @Volatile
    var mqtt: MqttPort? = null
    @Volatile
    var probes: ProbeManager? = null

    fun init(context: Context) {
        if (::settings.isInitialized) return
        settings = SettingsStore(context.applicationContext)
        api = ApiClient(settings)
        db = BufferDb.create(context.applicationContext)
    }
}
