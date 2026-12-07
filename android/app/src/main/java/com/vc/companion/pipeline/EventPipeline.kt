package com.vc.companion.pipeline

import android.os.Build
import com.vc.companion.core.ClockSync
import com.vc.companion.core.Ulid
import com.vc.companion.data.BufferDb
import com.vc.companion.data.OutboxMessage
import com.vc.companion.port.v1.Event
import com.vc.companion.port.v1.EventBatch
import com.vc.companion.port.v1.Upstream
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * 端侧事件化：原始信号 → 结构化事件 → 批量落盘。这里不做任何“该不该开口”的判断。
 */
class EventPipeline(
    private val db: BufferDb,
    private val accountId: String,
    private val deviceId: String,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mutex = Mutex()
    private val pending = mutableListOf<Event>()

    fun emit(
        type: String,
        attrs: Map<String, String>,
        durationMs: Long = 0,
        confidence: Float = 1.0f,
        tsMs: Long? = null,
    ) {
        val event = Event.newBuilder()
            .setEventId(Ulid.next())
            .setTsMs(tsMs ?: ClockSync.nowMs())
            .setDurationMs(durationMs.coerceAtLeast(0))
            .setType(type)
            .putAllAttrs(attrs.mapValues { it.value.take(1000) })
            .setConfidence(confidence.coerceIn(0f, 1f))
            .setLocalCtx("android:${Build.MODEL}")
            .build()
        synchronized(pending) { pending.add(event) }
    }

    fun flushAsync() {
        scope.launch { flush() }
    }

    suspend fun flush() {
        mutex.withLock {
            val events = synchronized(pending) {
                if (pending.isEmpty()) return
                val copy = pending.toList()
                pending.clear()
                copy
            }
            val now = System.currentTimeMillis()
            events.chunked(200).forEach { chunk ->
                val batch = EventBatch.newBuilder().addAllEvents(chunk).build()
                val upstream = Upstream.newBuilder()
                    .setMsgId(Ulid.next())
                    .setAccountId(accountId)
                    .setDeviceId(deviceId)
                    .setSentAtMs(ClockSync.nowMs())
                    .setSchemaVersion(1)
                    .setEvents(batch)
                    .build()
                db.outbox().insert(
                    OutboxMessage(
                        msgId = upstream.msgId,
                        payload = upstream.toByteArray(),
                        createdAt = now,
                        nextAttemptAt = now,
                    )
                )
            }
            db.outbox().trim(now - 24 * 3600 * 1000L)
        }
    }

    suspend fun pendingCount(): Int = db.outbox().count()

    fun close() {
        scope.cancel()
    }
}
