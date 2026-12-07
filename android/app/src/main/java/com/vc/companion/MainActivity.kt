package com.vc.companion

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import com.vc.companion.executor.IntentActionReceiver
import com.vc.companion.port.v1.Feedback
import com.vc.companion.service.CompanionService
import com.vc.companion.ui.CompanionRoot

class MainActivity : ComponentActivity() {

    private val viewModel: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        handleIntent(intent)
        setContent {
            CompanionRoot(viewModel)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        val intentId = intent?.getStringExtra(IntentActionReceiver.EXTRA_INTENT_ID) ?: return
        val mqtt = AppGraph.mqtt
        if (mqtt != null) {
            mqtt.sendFeedback(intentId, Feedback.Reaction.OPENED)
        } else {
            CompanionService.start(this)
        }
        viewModel.refresh()
    }
}
