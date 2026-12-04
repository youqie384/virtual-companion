package com.vc.companion.sensors

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.google.android.gms.location.ActivityRecognitionResult
import com.vc.companion.AppGraph
import com.vc.companion.probe.probes.MotionProbe

class ActivityReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val result = ActivityRecognitionResult.extractResult(intent) ?: return
        val probe = AppGraph.probes?.get("motion") as? MotionProbe ?: return
        probe.onActivityResult(result)
    }

    companion object {
        const val ACTION = "com.vc.companion.ACTIVITY_RESULT"
    }
}
