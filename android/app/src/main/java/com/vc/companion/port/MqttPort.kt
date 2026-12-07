package com.vc.companion.port

import com.hivemq.client.mqtt.MqttClient
import com.hivemq.client.mqtt.datatypes.MqttQos
import com.hivemq.client.mqtt.mqtt5.Mqtt5AsyncClient
import com.vc.companion.core.ClockSync
import com.vc.companion.core.SettingsStore
import com.vc.companion.core.Ulid
import com.vc.companion.data.BufferDb
import com.vc.companion.data.OutboxMessage
import com.vc.companion.pipeline.EventPipeline
import com.vc.companion.port.v1.Ack
import com.vc.companion.port.v1.ActuatorCapability
import com.vc.companion.port.v1.CapabilityManifest
import com.vc.companion.port.v1.Downstream
import com.vc.companion.port.v1.Feedback
import com.vc.companion.port.v1.Heartbeat
import com.vc.companion.port.v1.Intent as PortIntent
import com.vc.companion.port.v1.PresencePolicy
import com.vc.companion.port.v1.SensorCapability
import com.vc.companion.port.v1.Upstream
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.util.concurrent.atomic.AtomicBoolean

/**
 * MQTT 5 端口：presence 状态机、缓冲重发、应用层回执与时钟校正。
 */
class MqttPort(
    private val store: SettingsStore,
    private val db: BufferDb,
    private val pipeline: EventPipeline,
    private val capabilityProvider: (() -> List<SensorCapability>)? = null,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var client: Mqtt5AsyncClient? = null
    private val connecting = AtomicBoolean(false)

    var configHandler: ((Map<String, String>) -> Unit)? = null

    @Volatile
    private var closed = false

    val isConnected: Boolean
        get() = connected && client?.state?.isConnected == true

    @Volatile
    var connected: Boolean = false
        private set

    private val recentFeedback = mutableMapOf<String, Long>()

    private var reconnectDelayMs = 2_000L

    var intentHandler: ((PortIntent, String) -> Unit)? = null
    var connectionListener: ((Boolean) -> Unit)? = null
    var onConnected: (() -> Unit)? = null

    private val accountId get() = store.accountId ?: ""
    private val deviceId get() = store.deviceId
    private val upTopic get() = "v1/$accountId/$deviceId/up"
    private val downTopic get() = "v1/$accountId/$deviceId/down"
    private val presenceTopic get() = "v1/$accountId/$deviceId/presence"

    fun connect() {
        if (accountId.isBlank() || closed || connecting.getAndSet(true)) return
        runCatching { client?.disconnect() }
        val builder = MqttClient.builder()
            .useMqttVersion5()
            .identifier(deviceId)
            .serverHost(store.mqttHost)
            .serverPort(store.mqttPort)
        if (store.mqttUseTls || store.mqttPort == 8883) {
            builder.sslWithDefaultConfig()
        }
        builder.addDisconnectedListener {
            connected = false
            connecting.set(false)
            connectionListener?.invoke(false)
            if (!closed) scheduleReconnect()
        }
        val mqtt = builder.buildAsync()
        client = mqtt

        val connectBuilder = mqtt.connectWith()
            .keepAlive(30)
            .cleanStart(true)
        store.credential?.takeIf { it.isNotBlank() }?.let { cred ->
            connectBuilder.simpleAuth()
                .username(deviceId)
                .password(cred.toByteArray())
                .applySimpleAuth()
        }
        connectBuilder
            .willPublish()
            .topic(presenceTopic)
            .payload("offline".toByteArray())
            .qos(MqttQos.AT_LEAST_ONCE)
            .retain(true)
            .delayInterval(10)
            .applyWillPublish()

        connectBuilder.send().whenComplete { _, error ->
            connecting.set(false)
            if (error == null) {
                reconnectDelayMs = 2_000L
                connected = true
                publishPresence("online")
                subscribeDown()
                onConnected?.invoke()
                connectionListener?.invoke(true)
            } else {
                connected = false
                connectionListener?.invoke(false)
                scheduleReconnect()
            }
        }
    }

    fun ensureConnected() {
        if (closed || isConnected || connecting.get()) return
        connected = false
        connect()
    }

    fun reconnectNow() {
        if (closed) return
        reconnectDelayMs = 2_000L
        connecting.set(false)
        connected = false
        connect()
    }

    private fun scheduleReconnect() {
        val delayMs = reconnectDelayMs
        reconnectDelayMs = (reconnectDelayMs * 2).coerceAtMost(60_000L)
        scope.launch {
            kotlinx.coroutines.delay(delayMs)
            if (!closed && !connected) connect()
        }
    }

    private fun subscribeDown() {
        client?.subscribeWith()
            ?.topicFilter(downTopic)
            ?.qos(MqttQos.AT_LEAST_ONCE)
            ?.callback { publish -> handleDownstream(publish.payloadAsBytes) }
            ?.send()
    }

    private fun handleDownstream(bytes: ByteArray) {
        val message = try {
            Downstream.parseFrom(bytes)
        } catch (_: Exception) {
            return
        }
        when (message.bodyCase) {
            Downstream.BodyCase.INTENT -> intentHandler?.invoke(message.intent, message.msgId)
            Downstream.BodyCase.TIME_SYNC -> ClockSync.applyTimeSync(
                message.timeSync.serverWallMs,
                message.timeSync.echoDeviceMonotonicMs,
            )
            Downstream.BodyCase.CONFIG -> configHandler?.invoke(message.config.kvMap)
            Downstream.BodyCase.ACK -> scope.launch {
                val ack = message.ack
                when (ack.result) {
                    Ack.Result.OK, Ack.Result.REJECTED -> db.outbox().delete(ack.ackMsgId)
                    Ack.Result.THROTTLED -> db.outbox().markAttempt(
                        ack.ackMsgId,
                        System.currentTimeMillis() + 60_000,
                    )
                    else -> Unit
                }
            }
            else -> Unit
        }
    }

    private fun publishPresence(state: String) {
        client?.publishWith()
            ?.topic(presenceTopic)
            ?.payload(state.toByteArray())
            ?.qos(MqttQos.AT_LEAST_ONCE)
            ?.retain(true)
            ?.send()
    }

    fun enqueueManifest() {
        val sensors = capabilityProvider?.invoke()?.takeIf { it.isNotEmpty() } ?: defaultSensors()
        val builder = CapabilityManifest.newBuilder()
            .setFormFactor("phone")
            .setFwVersion("android-0.1.0")
        sensors.forEach { builder.addSensors(it) }
        val manifest = builder
            .addActuators(ActuatorCapability.newBuilder().setCapability("notification").setMaxLen(200).setInterruptible(true).build())
            .addActuators(ActuatorCapability.newBuilder().setCapability("speech.tts").setMaxLen(200).setInterruptible(true).build())
            .addActuators(ActuatorCapability.newBuilder().setCapability("haptic").setInterruptible(true).build())
            .addActuators(ActuatorCapability.newBuilder().setCapability("display.text").setMaxLen(400).build())
            .setPresence(
                PresencePolicy.newBuilder()
                    .setMode(PresencePolicy.Mode.ALWAYS_ON)
                    .setBatteryFloorPct(store.batteryFloorPct)
                    .setDutyCyclePct(100)
                    .build()
            )
            .build()
        enqueue(
            Upstream.newBuilder()
                .setAccountId(accountId)
                .setDeviceId(deviceId)
                .setSchemaVersion(1)
                .setManifest(manifest)
        )
    }

    private fun defaultSensors(): List<SensorCapability> = listOf(
        "usage.app", "notif.meta", "motion.activity", "motion.step", "env.light", "power.battery", "sys.screen",
    ).map { SensorCapability.newBuilder().setCapability(it).setSampleHz(0).build() } +
        SensorCapability.newBuilder().setCapability("audio.energy").setSampleHz(0).setOnDeviceModel(true).build()

    fun enqueueHeartbeat(batteryPct: Int, queueDepth: Int) {
        enqueue(
            Upstream.newBuilder()
                .setAccountId(accountId)
                .setDeviceId(deviceId)
                .setSchemaVersion(1)
                .setHeartbeat(
                    Heartbeat.newBuilder()
                        .setDeviceMonotonicMs(ClockSync.monotonicMs())
                        .setDeviceWallMs(System.currentTimeMillis())
                        .setBatteryPct(batteryPct)
                        .setQueueDepth(queueDepth)
                        .build()
                )
        )
    }

    fun sendFeedback(intentId: String, reaction: Feedback.Reaction, note: String = "") {
        val key = "$intentId:${reaction.number}"
        val now = System.currentTimeMillis()
        synchronized(recentFeedback) {
            val last = recentFeedback[key]
            if (last != null && now - last < 2000) return
            recentFeedback[key] = now
            if (recentFeedback.size > 100) recentFeedback.clear()
        }
        val builder = Upstream.newBuilder()
            .setAccountId(accountId)
            .setDeviceId(deviceId)
            .setSchemaVersion(1)
            .setFeedback(
                Feedback.newBuilder()
                    .setIntentId(intentId)
                    .setDeviceId(deviceId)
                    .setReaction(reaction)
                    .setLatencyMs(0)
                    .setNote(note.take(200))
                    .build()
            )
        val upstream = builder.setMsgId(Ulid.next()).setSentAtMs(ClockSync.nowMs()).build()
        val ts = System.currentTimeMillis()
        scope.launch {
            db.outbox().insert(
                OutboxMessage(upstream.msgId, upstream.toByteArray(), ts, nextAttemptAt = ts)
            )
            flush()
        }
    }

    private fun enqueue(builder: Upstream.Builder) {
        val upstream = builder.setMsgId(Ulid.next()).setSentAtMs(ClockSync.nowMs()).build()
        val now = System.currentTimeMillis()
        scope.launch {
            db.outbox().insert(
                OutboxMessage(upstream.msgId, upstream.toByteArray(), now, nextAttemptAt = now)
            )
        }
    }

    fun flushAsync() {
        scope.launch { flush() }
    }

    suspend fun flush() {
        pipeline.flush()
        val mqtt = client ?: return
        if (!connected) return
        val now = System.currentTimeMillis()
        db.outbox().due(now, 20).forEach { message ->
            mqtt.publishWith()
                .topic(upTopic)
                .payload(message.payload)
                .qos(MqttQos.AT_LEAST_ONCE)
                .send()
                .whenComplete { _, error ->
                    val backoffMs = if (error == null) {
                        30_000L
                    } else {
                        (5_000L shl message.attempts.coerceAtMost(4))
                    }
                    scope.launch {
                        db.outbox().markAttempt(
                            message.msgId,
                            System.currentTimeMillis() + backoffMs,
                        )
                    }
                }
        }
    }

    fun disconnect() {
        closed = true
        publishPresence("offline")
        connected = false
        client?.disconnect()
        client = null
        connectionListener?.invoke(false)
        scope.cancel()
    }
}
