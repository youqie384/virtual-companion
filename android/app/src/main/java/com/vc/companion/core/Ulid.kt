package com.vc.companion.core

import android.os.SystemClock

object Ulid {
    private const val ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

    fun next(tsMs: Long = System.currentTimeMillis()): String {
        var value = tsMs
        val head = CharArray(10)
        for (i in 9 downTo 0) {
            head[i] = ALPHABET[(value and 31L).toInt()]
            value = value ushr 5
        }
        val random = java.util.concurrent.ThreadLocalRandom.current()
        val tail = CharArray(16) { ALPHABET[random.nextInt(32)] }
        return String(head) + String(tail)
    }
}

object ClockSync {
    @Volatile
    var offsetMs: Long = 0L
        private set

    fun nowMs(): Long = System.currentTimeMillis() + offsetMs

    fun monotonicMs(): Long = SystemClock.elapsedRealtime()

    /**
     * 简化 NTP：rtt 从心跳回显的设备单调时钟算出，单边校正在接收时完成。
     */
    fun applyTimeSync(serverWallMs: Long, echoMonotonicMs: Long) {
        if (echoMonotonicMs <= 0) return
        val rtt = (monotonicMs() - echoMonotonicMs).coerceAtLeast(0)
        offsetMs = serverWallMs - System.currentTimeMillis() + rtt / 2
    }
}
