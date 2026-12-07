package com.vc.companion.core

data class ChatMessage(val role: String, val content: String, val tsMs: Long)

data class MemoryItem(
    val id: String,
    val kind: String,
    val content: String,
    val createdAtMs: Long,
    val layer: String = "long",
    val retention: Double = 1.0,
    val confidence: Double = 0.7,
)

data class CommitmentItem(
    val id: String,
    val content: String,
    val dueAtMs: Long?,
    val status: String,
    val createdAtMs: Long,
)

data class DraftItem(
    val id: String,
    val deviceId: String,
    val text: String,
    val action: String,
    val payloadJson: String,
    val createdAtMs: Long,
    val expiresAtMs: Long,
)

data class SignalView(
    val id: String,
    val signature: String,
    val weight: Double,
    val sampleCount: Int,
    val status: String,
)

data class SituationPolicyView(
    val situationId: String,
    val label: String,
    val weight: Double,
    val sampleCount: Int,
    val channel: String,
    val tone: String,
)

data class DiscoveryView(
    val note: String,
    val signals: List<SignalView>,
    val candidates: List<SignalView>,
    val policies: List<SituationPolicyView>,
)

data class DeviceView(
    val id: String,
    val presence: String,
    val formFactor: String,
    val lastSeenMs: Long,
)

data class MindStateView(
    val energy: Double,
    val cognitiveLoad: Double,
    val socialBattery: Double,
    val availability: String,
    val confidence: Double,
    val tsMs: Long,
)

data class StatusView(
    val devices: List<DeviceView>,
    val state: MindStateView?,
    val budgetUsed: Int,
    val budgetCap: Int,
    val situationCount: Int,
    val mqttConnected: Boolean,
    val featuresVersion: String,
    val predictionRatio: Double = 0.0,
    val predictionMutations: Int = 0,
)

data class EvaluationView(
    val gate: Double,
    val episodes: Int,
    val cd: Int,
    val fa: Int,
    val mn: Int,
    val nr: Int,
    val precision: Double,
    val recall: Double,
    val f1: Double,
    val accuracy: Double,
    val falseAlarmRate: Double,
    val windowDays: Int,
    val tsMs: Long,
)

