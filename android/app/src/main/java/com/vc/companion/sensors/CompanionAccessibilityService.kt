package com.vc.companion.sensors

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.Context
import android.content.Intent
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityManager
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import android.widget.Toast
import com.vc.companion.AppGraph
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * 设备操作能力：读取当前界面文字、打开应用、点击、输入、滑动、系统导航。
 *
 * 安全边界：
 * - 所有动作都来自服务端 ACT 草稿，且必须由用户在通知/草稿收件箱中确认；
 * - 支付/银行/钱包类应用直接拦截；密码输入框不读不点不填；
 * - 屏幕文字只在用户主动开启“屏幕读取”后上报。
 */
class CompanionAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        private var instance: CompanionAccessibilityService? = null

        private val BLOCKED_PREFIXES = listOf(
            "com.eg.android.AlipayGphone", "com.unionpay", "com.icbc", "com.abc",
            "com.bankcomm", "com.cmbchina", "com.chinamworld", "com.ccb", "com.spdb",
            "com.cib", "com.psbc", "com.bankofbeijing", "com.pingan.paces",
            "com.xiaomi.wallet", "com.mipay.wallet", "com.android.vending.billing",
            "com.x8bit.bitwarden", "com.agilebits.onepassword", "com.lastpass.lpandroid",
            "keepass2android.keepass2android", "com.kunzisoft.keepass.free",
        )

        private val INTERACTION_BLOCKED_PREFIXES = listOf(
            "com.android.settings", "com.android.packageinstaller",
            "com.google.android.packageinstaller", "com.android.permissioncontroller",
            "com.google.android.permissioncontroller",
        )

        fun isConnected(): Boolean = instance != null

        fun isEnabled(context: Context): Boolean {
            val manager = context.getSystemService(Context.ACCESSIBILITY_SERVICE) as AccessibilityManager
            return manager.getEnabledAccessibilityServiceList(AccessibilityServiceInfo.FEEDBACK_ALL_MASK)
                .any { it.resolveInfo?.serviceInfo?.packageName == context.packageName }
        }

        fun isBlocked(packageName: String): Boolean =
            BLOCKED_PREFIXES.any { packageName == it || packageName.startsWith("$it.") }

        fun isInteractionBlocked(packageName: String): Boolean =
            INTERACTION_BLOCKED_PREFIXES.any { packageName == it || packageName.startsWith("$it.") }

        /** 由 IntentActionReceiver 在用户确认后调用；返回是否执行成功。 */
        fun execute(action: String, payloadJson: String): Boolean {
            val service = instance ?: return false
            val payload = runCatching { JSONObject(payloadJson.ifBlank { "{}" }) }.getOrElse { JSONObject() }
            return runCatching { service.perform(action, payload) }.getOrDefault(false)
        }
    }

    private var lastScreenHash = 0
    private var lastScreenAt = 0L
    private var gestureThread: HandlerThread? = null
    private var gestureHandler: Handler? = null

    override fun onServiceConnected() {
        instance = this
        gestureThread = HandlerThread("vc-gesture").apply { start() }
        gestureHandler = gestureThread?.looper?.let { Handler(it) }
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        gestureThread?.quitSafely()
        gestureThread = null
        gestureHandler = null
        super.onDestroy()
    }

    override fun onInterrupt() = Unit

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null || !AppGraph.settings.screenReadEnabled) return
        if (event.eventType != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED &&
            event.eventType != AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED
        ) return
        val packageName = event.packageName?.toString().orEmpty()
        if (packageName.isBlank() || packageName == this.packageName || isBlocked(packageName)) return
        val now = SystemClock.elapsedRealtime()
        if (now - lastScreenAt < 4000) return
        lastScreenAt = now
        emitScreen(packageName)
    }

    private fun perform(action: String, payload: JSONObject): Boolean {
        // 从通知栏确认时，通知 shade 会挡在前台；先收起它，否则点按/输入会作用在 shade 上。
        val shadeClosed = collapseShadeIfNeeded()
        if (shadeClosed && action == "ui.global" && payload.optString("name") == "back") return true
        val activePkg = rootInActiveWindow?.packageName?.toString().orEmpty()
        if (action in setOf("ui.tap_text", "ui.input_text", "ui.swipe") &&
            activePkg.isNotBlank() && (isBlocked(activePkg) || isInteractionBlocked(activePkg))
        ) {
            toast("高风险应用已拦截")
            return false
        }
        return when (action) {
            "ui.open_app" -> openApp(payload.optString("package"))
            "ui.tap_text" -> tapText(payload.optString("text"))
            "ui.input_text" -> inputText(payload.optString("text"))
            "ui.swipe" -> swipe(payload.optString("direction"))
            "ui.global" -> global(payload.optString("name"))
            "ui.read_screen" -> emitScreen(activePkg)
            else -> false
        }
    }

    private fun collapseShadeIfNeeded(): Boolean {
        val shadeFocused = windows?.any {
            it.type == AccessibilityWindowInfo.TYPE_SYSTEM && it.isFocused
        } == true
        if (!shadeFocused) return false
        performGlobalAction(GLOBAL_ACTION_BACK)
        Thread.sleep(350)
        return true
    }

    private fun openApp(packageName: String): Boolean {
        if (packageName.isBlank() || isBlocked(packageName)) {
            toast("高风险应用已拦截")
            return false
        }
        val intent = packageManager.getLaunchIntentForPackage(packageName) ?: return false
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(intent)
        return true
    }

    private fun tapText(text: String): Boolean {
        if (text.isBlank()) return false
        val root = rootInActiveWindow ?: return false
        val nodes = root.findAccessibilityNodeInfosByText(text)
            .ifEmpty { findByDescription(root, text) }
        val target = nodes.firstOrNull { it.isVisibleToUser } ?: return false
        if (target.isPassword) return false
        var clickable: AccessibilityNodeInfo? = target
        while (clickable != null && !clickable.isClickable) clickable = clickable.parent
        if (clickable != null && clickable.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return true
        val rect = Rect()
        target.getBoundsInScreen(rect)
        if (rect.isEmpty) return false
        return gestureTap(rect.exactCenterX(), rect.exactCenterY())
    }

    private fun inputText(text: String): Boolean {
        if (text.isEmpty()) return false
        val root = rootInActiveWindow ?: return false
        val node = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: findEditable(root) ?: return false
        if (node.isPassword) return false
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        return node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
    }

    private fun swipe(direction: String): Boolean {
        val metrics = resources.displayMetrics
        val width = metrics.widthPixels.toFloat()
        val height = metrics.heightPixels.toFloat()
        val (startX, startY, endX, endY) = when (direction) {
            "up" -> Quad(width / 2, height * 0.75f, width / 2, height * 0.25f)
            "down" -> Quad(width / 2, height * 0.25f, width / 2, height * 0.75f)
            "left" -> Quad(width * 0.8f, height / 2, width * 0.2f, height / 2)
            "right" -> Quad(width * 0.2f, height / 2, width * 0.8f, height / 2)
            else -> return false
        }
        return gestureSwipe(startX, startY, endX, endY)
    }

    private fun global(name: String): Boolean {
        val action = when (name) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            else -> return false
        }
        return performGlobalAction(action)
    }

    private fun emitScreen(packageName: String): Boolean {
        if (!AppGraph.settings.screenReadEnabled || packageName.isBlank() || isBlocked(packageName)) return false
        val root = rootInActiveWindow
        // 不回读自己的界面，避免把 App 内文案当成用户屏幕内容。
        if (root?.packageName?.toString() == this.packageName) return false
        val app = root?.packageName?.toString().takeUnless { it.isNullOrBlank() } ?: packageName
        val text = snapshot(root)
        if (text.isBlank()) return false
        val hash = text.hashCode()
        if (hash == lastScreenHash) return false
        lastScreenHash = hash
        AppGraph.pipeline?.emit("ui.screen", mapOf(
            "app" to app,
            "text" to text,
            "source" to "accessibility",
        ))
        AppGraph.pipeline?.flushAsync()
        return true
    }

    private fun snapshot(root: AccessibilityNodeInfo?): String {
        val builder = StringBuilder()
        collectText(root, builder, 0)
        return builder.toString().trim().take(1000)
    }

    private fun collectText(node: AccessibilityNodeInfo?, builder: StringBuilder, depth: Int) {
        if (node == null || depth > 30 || builder.length >= 1000) return
        if (node.isPassword) {
            builder.append("[密码] ")
        } else {
            node.text?.toString()?.takeIf { it.isNotBlank() }?.let {
                builder.append(it.take(80)).append(' ')
            }
            node.contentDescription?.toString()?.takeIf { it.isNotBlank() && it != node.text }?.let {
                builder.append(it.take(80)).append(' ')
            }
        }
        for (index in 0 until node.childCount) {
            collectText(node.getChild(index), builder, depth + 1)
            if (builder.length >= 1000) return
        }
    }

    private fun findByDescription(root: AccessibilityNodeInfo, text: String): List<AccessibilityNodeInfo> {
        val results = mutableListOf<AccessibilityNodeInfo>()
        fun walk(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || depth > 30 || results.size >= 10) return
            if (node.contentDescription?.toString()?.contains(text) == true) results.add(node)
            for (index in 0 until node.childCount) walk(node.getChild(index), depth + 1)
        }
        walk(root, 0)
        return results
    }

    private fun findEditable(root: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        if (root.isEditable && root.isVisibleToUser) return root
        for (index in 0 until root.childCount) {
            findEditable(root.getChild(index) ?: continue)?.let { return it }
        }
        return null
    }

    private fun gestureTap(x: Float, y: Float): Boolean {
        val path = Path().apply { moveTo(x, y) }
        return dispatch(path, 60)
    }

    private fun gestureSwipe(startX: Float, startY: Float, endX: Float, endY: Float): Boolean {
        val path = Path().apply {
            moveTo(startX, startY)
            lineTo(endX, endY)
        }
        return dispatch(path, 320)
    }

    private fun dispatch(path: Path, durationMs: Long): Boolean {
        val latch = CountDownLatch(1)
        var ok = false
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, durationMs))
            .build()
        val sent = dispatchGesture(gesture, object : GestureResultCallback() {
            override fun onCompleted(description: GestureDescription?) {
                ok = true
                latch.countDown()
            }

            override fun onCancelled(description: GestureDescription?) {
                latch.countDown()
            }
        }, gestureHandler)
        if (!sent) return false
        latch.await(3, TimeUnit.SECONDS)
        return ok
    }

    private fun toast(message: String) {
        android.os.Handler(mainLooper).post {
            Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
        }
    }

    private data class Quad(val startX: Float, val startY: Float, val endX: Float, val endY: Float)
}
