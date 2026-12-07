package com.vc.companion

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.vc.companion.core.ChatMessage
import com.vc.companion.core.CommitmentItem
import com.vc.companion.core.DiscoveryView
import com.vc.companion.core.DraftItem
import com.vc.companion.core.EvaluationView
import com.vc.companion.core.MemoryItem
import com.vc.companion.core.StatusView
import com.vc.companion.sensors.CompanionAccessibilityService
import com.vc.companion.service.CompanionService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class UiState(
    val paired: Boolean,
    val onboardingDone: Boolean,
    val serverUrl: String,
    val deviceId: String,
    val busy: Boolean = false,
    val pairingStatus: String? = null,
    val message: String? = null,
    val messages: List<ChatMessage> = emptyList(),
    val discovery: DiscoveryView? = null,
    val evaluation: EvaluationView? = null,
    val memories: List<MemoryItem> = emptyList(),
    val commitments: List<CommitmentItem> = emptyList(),
    val drafts: List<DraftItem> = emptyList(),
    val status: StatusView? = null,
    val chatting: Boolean = false,
)

class MainViewModel(application: Application) : AndroidViewModel(application) {

    private val settings = AppGraph.settings
    private val api = AppGraph.api

    private val _state = MutableStateFlow(
        UiState(
            paired = settings.paired,
            onboardingDone = settings.onboardingDone,
            serverUrl = settings.serverUrl,
            deviceId = settings.deviceId,
        )
    )
    val state = _state.asStateFlow()

    init {
        if (settings.paired) refresh()
    }

    fun setServerUrl(url: String) {
        settings.serverUrl = url
        _state.value = _state.value.copy(serverUrl = url)
    }

    fun consumeMessage() {
        _state.value = _state.value.copy(message = null)
    }

    fun pair(token: String) {
        if (token.isBlank()) {
            _state.value = _state.value.copy(message = "先填入电脑上生成的配对令牌")
            return
        }
        viewModelScope.launch {
            _state.value = _state.value.copy(busy = true, pairingStatus = "正在提交配对…", message = null)
            try {
                val claim = api.claimPairing(token)
                val pollToken = claim.optString("poll_token")
                if (pollToken.isBlank()) throw IllegalStateException("服务端没有返回轮询令牌")
                var attempts = 0
                while (attempts < 90) {
                    attempts++
                    val result = api.pollPairing(pollToken)
                    when (result.optString("status")) {
                        "pending" -> {
                            _state.value = _state.value.copy(pairingStatus = "等待电脑上确认…（$attempts）")
                            delay(2000)
                        }
                        "paired" -> {
                            settings.savePairing(
                                accountId = result.optString("account_id"),
                                credential = result.optString("credential"),
                                userToken = result.optString("user_token").takeIf { it.isNotBlank() },
                                hmacKeyB64 = result.optString("hmac_key_b64").takeIf { it.isNotBlank() },
                                mqttHost = result.optString("mqtt_host", "10.0.2.2"),
                                mqttPort = result.optInt("mqtt_port", 1883),
                            )
                            settings.onboardingDone = true
                            _state.value = _state.value.copy(
                                paired = true,
                                onboardingDone = true,
                                busy = false,
                                pairingStatus = null,
                                message = "配对成功",
                            )
                            CompanionService.start(getApplication())
                            refresh()
                            return@launch
                        }
                        else -> throw IllegalStateException("配对已过期，请重新生成")
                    }
                }
                throw IllegalStateException("等待确认超时，请重新配对")
            } catch (error: Exception) {
                _state.value = _state.value.copy(
                    busy = false,
                    pairingStatus = null,
                    message = error.message ?: "配对失败",
                )
            }
        }
    }

    fun refresh() {
        viewModelScope.launch {
            _state.value = _state.value.copy(busy = true)
            try {
                val history = api.history()
                val status = runCatching { api.status() }.getOrNull()
                val drafts = runCatching { api.drafts() }.getOrElse { _state.value.drafts }
                val commitments = runCatching { api.commitments() }.getOrElse { _state.value.commitments }
                val memories = runCatching { api.memories() }.getOrElse { _state.value.memories }
                _state.value = _state.value.copy(
                    busy = false,
                    messages = history,
                    status = status,
                    drafts = drafts,
                    commitments = commitments,
                    memories = memories,
                )
            } catch (error: Exception) {
                _state.value = _state.value.copy(busy = false, message = error.message ?: "刷新失败")
            }
        }
    }

    fun sendMessage(text: String, onFailed: ((String) -> Unit)? = null) {
        val trimmed = text.trim()
        if (trimmed.isEmpty() || _state.value.chatting) return
        val optimistic = ChatMessage("user", trimmed, System.currentTimeMillis())
        viewModelScope.launch {
            _state.value = _state.value.copy(
                chatting = true,
                messages = _state.value.messages + optimistic,
            )
            try {
                api.chat(trimmed)
                _state.value = _state.value.copy(chatting = false, messages = api.history())
            } catch (error: Exception) {
                _state.value = _state.value.copy(
                    chatting = false,
                    messages = _state.value.messages.filterNot { it === optimistic },
                    message = error.message ?: "发送失败",
                )
                onFailed?.invoke(trimmed)
            }
        }
    }

    fun completeOnboarding(answers: Map<String, String>) {
        viewModelScope.launch {
            _state.value = _state.value.copy(busy = true)
            try {
                api.onboarding(answers)
                settings.onboardingDone = true
                _state.value = _state.value.copy(onboardingDone = true, busy = false, message = "画像已建立")
                refresh()
            } catch (error: Exception) {
                _state.value = _state.value.copy(busy = false, message = error.message ?: "保存失败")
            }
        }
    }

    fun deleteMemory(memoryId: String) {
        viewModelScope.launch {
            try {
                api.deleteMemory(memoryId)
                _state.value = _state.value.copy(
                    memories = _state.value.memories.filterNot { it.id == memoryId },
                    message = "已删除这条记忆",
                )
            } catch (error: Exception) {
                _state.value = _state.value.copy(message = error.message ?: "删除失败")
            }
        }
    }

    fun confirmDraft(item: DraftItem) {
        viewModelScope.launch {
            try {
                val response = api.confirmDraft(item.action, item.payloadJson, item.id)
                val execute = response.optJSONObject("execute")
                val message = if (execute != null) {
                    val actionName = execute.optString("action")
                    val payload = execute.optJSONObject("payload")?.toString() ?: "{}"
                    val done = CompanionAccessibilityService.isConnected() &&
                        withContext(Dispatchers.IO) {
                            CompanionAccessibilityService.execute(actionName, payload)
                        }
                    when {
                        !CompanionAccessibilityService.isConnected() -> "请先在状态页开启无障碍权限"
                        done -> "已执行：$actionName"
                        else -> "操作失败或被安全规则拦截"
                    }
                } else {
                    "已按草稿创建"
                }
                _state.value = _state.value.copy(
                    drafts = _state.value.drafts.filterNot { it.id == item.id },
                    commitments = api.commitments(),
                    message = message,
                )
            } catch (error: Exception) {
                _state.value = _state.value.copy(message = error.message ?: "确认失败")
            }
        }
    }

    fun cancelDraft(item: DraftItem) {
        viewModelScope.launch {
            try {
                api.cancelDraft(item.id)
                _state.value = _state.value.copy(
                    drafts = _state.value.drafts.filterNot { it.id == item.id },
                    message = "已取消草稿",
                )
            } catch (error: Exception) {
                _state.value = _state.value.copy(message = error.message ?: "取消失败")
            }
        }
    }

    fun completeCommitment(commitmentId: String) {
        viewModelScope.launch {
            try {
                api.completeCommitment(commitmentId)
                _state.value = _state.value.copy(
                    commitments = _state.value.commitments.filterNot { it.id == commitmentId },
                    message = "已完成这条承诺",
                )
            } catch (error: Exception) {
                _state.value = _state.value.copy(message = error.message ?: "更新失败")
            }
        }
    }

    fun renameSituation(situationId: String, label: String) {
        viewModelScope.launch {
            runCatching { api.renameSituation(situationId, label) }
            refresh()
        }
    }

    fun startService() {
        CompanionService.start(getApplication())
        _state.value = _state.value.copy(message = "已请求启动前台服务")
    }

    fun reconnect() {
        CompanionService.reconnect(getApplication())
        _state.value = _state.value.copy(message = "正在重新连接…")
    }

    fun stopService() {
        CompanionService.stop(getApplication())
        _state.value = _state.value.copy(message = "已停止采集")
    }

    fun unpair() {
        CompanionService.stop(getApplication())
        settings.unpair()
        _state.value = UiState(
            paired = false,
            onboardingDone = false,
            serverUrl = settings.serverUrl,
            deviceId = settings.deviceId,
        )
    }

    fun deleteAccount() {
        viewModelScope.launch {
            try {
                api.deleteAccount()
                CompanionService.stop(getApplication())
                settings.unpair()
                _state.value = UiState(
                    paired = false,
                    onboardingDone = false,
                    serverUrl = settings.serverUrl,
                    deviceId = settings.deviceId,
                    message = "账户已进入 30 天冷静期，期满后物理删除",
                )
            } catch (error: Exception) {
                _state.value = _state.value.copy(message = error.message ?: "注销失败")
            }
        }
    }
}
