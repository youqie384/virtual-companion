package com.vc.companion.ui

import android.Manifest
import android.app.AppOpsManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Process
import android.provider.Settings as AndroidSettings
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AccessibilityNew
import androidx.compose.material.icons.rounded.AdminPanelSettings
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Bookmarks
import androidx.compose.material.icons.rounded.CheckCircleOutline
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.DirectionsWalk
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Key
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.QueryStats
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.ScreenshotMonitor
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.vc.companion.AppGraph
import com.vc.companion.BuildConfig
import com.vc.companion.MainViewModel
import com.vc.companion.UiState
import com.vc.companion.core.ChatMessage
import com.vc.companion.core.CommitmentItem
import com.vc.companion.core.DraftItem
import com.vc.companion.core.MemoryItem
import com.vc.companion.sensors.CompanionAccessibilityService
import com.vc.companion.service.CompanionService
import kotlinx.coroutines.delay
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private val TIME_FORMAT: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")
    .withZone(ZoneId.systemDefault())

private fun formatTime(tsMs: Long): String = TIME_FORMAT.format(Instant.ofEpochMilli(tsMs))

@Composable
fun CompanionRoot(vm: MainViewModel) {
    val state by vm.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    LaunchedEffect(state.message) {
        state.message?.let {
            Toast.makeText(context, it, Toast.LENGTH_SHORT).show()
            vm.consumeMessage()
        }
    }
    VirtualCompanionTheme {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            if (state.paired) MainScreen(state, vm) else SetupScreen(state, vm)
        }
    }
}

@Composable
private fun SetupScreen(state: UiState, vm: MainViewModel) {
    var server by remember { mutableStateOf(state.serverUrl) }
    var token by remember { mutableStateOf("") }
    Column(
        Modifier
            .fillMaxSize()
            .safeDrawingPadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 24.dp, vertical = 32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        Spacer(Modifier.height(16.dp))
        Box(
            Modifier
                .size(64.dp)
                .clip(RoundedCornerShape(20.dp))
                .background(MaterialTheme.colorScheme.primary),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                Icons.Rounded.AutoAwesome,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onPrimary,
                modifier = Modifier.size(32.dp),
            )
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                "智能伙伴",
                style = MaterialTheme.typography.displayMedium,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Text(
                "连接服务端，开启日常对话与智能协助",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
        }

        SurfaceCard {
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                OutlinedTextField(
                    value = server,
                    onValueChange = { server = it },
                    label = { Text("服务地址") },
                    leadingIcon = { Icon(Icons.Rounded.Dns, contentDescription = null) },
                    singleLine = true,
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = token,
                    onValueChange = { token = it },
                    label = { Text("配对令牌") },
                    leadingIcon = { Icon(Icons.Rounded.Key, contentDescription = null) },
                    singleLine = true,
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(
                    onClick = {
                        vm.setServerUrl(server.trim().trimEnd('/'))
                        vm.pair(token)
                    },
                    enabled = !state.busy,
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth().height(50.dp),
                ) {
                    if (state.busy) {
                        CircularProgressIndicator(
                            Modifier.size(18.dp),
                            strokeWidth = 2.dp,
                            color = MaterialTheme.colorScheme.onPrimary,
                        )
                        Spacer(Modifier.width(10.dp))
                    }
                    Text("开始配对", style = MaterialTheme.typography.titleMedium)
                }
                state.pairingStatus?.let {
                    Text(
                        it,
                        color = MaterialTheme.colorScheme.primary,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        }

        SurfaceCard {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("如何获取配对令牌", style = MaterialTheme.typography.titleMedium)
                Text(
                    if (BuildConfig.DEBUG) {
                        "在电脑的 virtual-companion 目录运行：\n" +
                            "../.venv/bin/python -m mind.app.cli session\n\n" +
                            "将输出的 token 填入上方，再运行：\n" +
                            "../.venv/bin/python -m mind.app.cli confirm <session_id>"
                    } else {
                        "请在电脑端或管理控制台生成配对令牌，填入上方并在控制台确认完成绑定。"
                    },
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        Text(
            "设备标识：${state.deviceId}",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MainScreen(state: UiState, vm: MainViewModel) {
    var tab by remember { mutableIntStateOf(0) }
    val imeVisible = WindowInsets.isImeVisible
    val keyboard = LocalSoftwareKeyboardController.current
    val focusManager = LocalFocusManager.current
    val connected = state.status?.mqttConnected == true ||
        state.status?.devices?.any { it.id == state.deviceId && it.presence == "online" } == true
    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        bottomBar = {
            if (!imeVisible) {
                Column {
                    HorizontalDivider(color = MaterialTheme.colorScheme.outline)
                    NavigationBar(
                        containerColor = MaterialTheme.colorScheme.surface,
                        tonalElevation = 0.dp,
                    ) {
                        NavigationBarItem(
                            selected = tab == 0,
                            onClick = {
                                focusManager.clearFocus()
                                keyboard?.hide()
                                tab = 0
                            },
                            icon = { Icon(Icons.AutoMirrored.Rounded.Chat, contentDescription = "对话") },
                            label = { Text("对话") },
                            colors = navColors(),
                        )
                        NavigationBarItem(
                            selected = tab == 1,
                            onClick = {
                                focusManager.clearFocus()
                                keyboard?.hide()
                                tab = 1
                                vm.refresh()
                            },
                            icon = {
                                BadgedBox(
                                    badge = {
                                        if (state.drafts.isNotEmpty()) {
                                            Badge { Text("${state.drafts.size}") }
                                        }
                                    }
                                ) {
                                    Icon(Icons.Rounded.Bookmarks, contentDescription = "记忆")
                                }
                            },
                            label = { Text("记忆") },
                            colors = navColors(),
                        )
                        NavigationBarItem(
                            selected = tab == 2,
                            onClick = {
                                focusManager.clearFocus()
                                keyboard?.hide()
                                tab = 2
                                vm.refresh()
                            },
                            icon = { Icon(Icons.Rounded.Settings, contentDescription = "设置") },
                            label = { Text("设置") },
                            colors = navColors(),
                        )
                    }
                }
            }
        },
    ) { padding ->
        Box(
            Modifier
                .padding(padding)
                .fillMaxSize()
                .background(MaterialTheme.colorScheme.background),
        ) {
            when (tab) {
                0 -> ChatScreen(state, vm, connected)
                1 -> MemoryInboxScreen(state, vm)
                else -> SettingsScreen(state, vm, connected)
            }
        }
    }
}

@Composable
private fun navColors() = NavigationBarItemDefaults.colors(
    selectedIconColor = MaterialTheme.colorScheme.primary,
    selectedTextColor = MaterialTheme.colorScheme.primary,
    indicatorColor = MaterialTheme.colorScheme.primaryContainer,
    unselectedIconColor = MaterialTheme.colorScheme.onSurfaceVariant,
    unselectedTextColor = MaterialTheme.colorScheme.onSurfaceVariant,
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ChatScreen(state: UiState, vm: MainViewModel, connected: Boolean) {
    var input by remember { mutableStateOf("") }
    val listState = rememberLazyListState()
    val keyboard = LocalSoftwareKeyboardController.current
    val focusManager = LocalFocusManager.current
    val imeVisible = WindowInsets.isImeVisible
    val dismissKeyboard: () -> Unit = {
        focusManager.clearFocus()
        keyboard?.hide()
    }
    BackHandler(enabled = imeVisible) { dismissKeyboard() }
    LaunchedEffect(state.messages.size, state.chatting) {
        if (state.messages.isNotEmpty()) {
            val target = if (state.chatting) state.messages.size else state.messages.lastIndex
            listState.animateScrollToItem(target)
        }
    }
    val send: () -> Unit = {
        val text = input.trim()
        if (text.isNotEmpty() && !state.chatting) {
            input = ""
            dismissKeyboard()
            vm.sendMessage(text) { failedText ->
                if (input.isBlank()) input = failedText
            }
        }
    }
    Column(Modifier.fillMaxSize().imePadding()) {
        Surface(color = MaterialTheme.colorScheme.surface) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                AssistantAvatar(sizeDp = 38)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        "智能伙伴",
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    Spacer(Modifier.height(2.dp))
                    StatusPill(connected, onlineText = "在线", offlineText = "连接中")
                }
                IconButton(onClick = { vm.refresh() }, enabled = !state.busy) {
                    Icon(
                        Icons.Rounded.Refresh,
                        contentDescription = "刷新对话",
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outline)
        Box(
            Modifier
                .weight(1f)
                .fillMaxWidth()
                .pointerInput(Unit) { detectTapGestures { dismissKeyboard() } }
        ) {
            if (state.messages.isEmpty()) {
                EmptyChat(onQuickSend = { prompt -> vm.sendMessage(prompt) })
            } else {
                LazyColumn(
                    state = listState,
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    items(
                        items = state.messages,
                        key = { "${it.tsMs}_${it.role}_${it.content.hashCode()}" },
                    ) { message -> MessageBubble(message) }
                    if (state.chatting) {
                        item { ThinkingBubble() }
                    }
                }
            }
        }
        ChatComposer(
            input = input,
            onInput = { input = it },
            chatting = state.chatting,
            onSend = send,
        )
    }
}

@Composable
private fun EmptyChat(onQuickSend: (String) -> Unit) {
    val starters = listOf(
        "帮我梳理今天的待办",
        "提醒我今晚 8 点复盘",
        "记住我的常用偏好",
    )
    Column(
        Modifier.fillMaxSize().padding(horizontal = 24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Box(
            Modifier
                .size(68.dp)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.primaryContainer),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                Icons.Rounded.AutoAwesome,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(32.dp),
            )
        }
        Spacer(Modifier.height(18.dp))
        Text(
            "有什么可以帮你的？",
            style = MaterialTheme.typography.titleLarge,
            color = MaterialTheme.colorScheme.onBackground,
        )
        Spacer(Modifier.height(6.dp))
        Text(
            "随时聊天、记录备忘或安排提醒",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(22.dp))
        Column(
            Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            starters.forEach { prompt ->
                Surface(
                    shape = RoundedCornerShape(20.dp),
                    color = MaterialTheme.colorScheme.surface,
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                    modifier = Modifier.clip(RoundedCornerShape(20.dp)).clickable { onQuickSend(prompt) },
                ) {
                    Text(
                        prompt,
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurface,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun MessageBubble(message: ChatMessage) {
    val isUser = message.role == "user"
    Row(
        Modifier.fillMaxWidth(),
        horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
        verticalAlignment = Alignment.Bottom,
    ) {
        if (!isUser) {
            AssistantAvatar(sizeDp = 30)
            Spacer(Modifier.width(8.dp))
        }
        Column(horizontalAlignment = if (isUser) Alignment.End else Alignment.Start) {
            Surface(
                color = if (isUser) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surface,
                contentColor = if (isUser) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface,
                shape = RoundedCornerShape(
                    topStart = 18.dp,
                    topEnd = 18.dp,
                    bottomStart = if (isUser) 18.dp else 4.dp,
                    bottomEnd = if (isUser) 4.dp else 18.dp,
                ),
                border = if (isUser) null else BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                modifier = Modifier.widthIn(max = 296.dp),
            ) {
                Text(
                    message.content,
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                    style = MaterialTheme.typography.bodyLarge,
                )
            }
            Spacer(Modifier.height(3.dp))
            Text(
                formatTime(message.tsMs),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun ThinkingBubble() {
    Row(verticalAlignment = Alignment.Bottom) {
        AssistantAvatar(sizeDp = 30)
        Spacer(Modifier.width(8.dp))
        Surface(
            color = MaterialTheme.colorScheme.surface,
            shape = RoundedCornerShape(topStart = 18.dp, topEnd = 18.dp, bottomStart = 4.dp, bottomEnd = 18.dp),
            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        ) {
            Row(
                Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CircularProgressIndicator(
                    Modifier.size(14.dp),
                    strokeWidth = 1.5.dp,
                    color = MaterialTheme.colorScheme.primary,
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    "正在思考…",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun AssistantAvatar(sizeDp: Int = 32) {
    Box(
        Modifier
            .size(sizeDp.dp)
            .clip(CircleShape)
            .background(MaterialTheme.colorScheme.primaryContainer),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            Icons.Rounded.AutoAwesome,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.primary,
            modifier = Modifier.size((sizeDp * 0.54f).dp),
        )
    }
}

@Composable
private fun ChatComposer(
    input: String,
    onInput: (String) -> Unit,
    chatting: Boolean,
    onSend: () -> Unit,
) {
    Surface(color = MaterialTheme.colorScheme.surface) {
        Column {
            HorizontalDivider(color = MaterialTheme.colorScheme.outline)
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp),
                verticalAlignment = Alignment.Bottom,
            ) {
                OutlinedTextField(
                    value = input,
                    onValueChange = onInput,
                    placeholder = {
                        Text("输入消息…", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    },
                    modifier = Modifier.weight(1f),
                    shape = RoundedCornerShape(24.dp),
                    maxLines = 4,
                    textStyle = MaterialTheme.typography.bodyLarge,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = MaterialTheme.colorScheme.primary,
                        unfocusedBorderColor = Color.Transparent,
                        focusedContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                        unfocusedContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                        cursorColor = MaterialTheme.colorScheme.primary,
                    ),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { onSend() }),
                )
                Spacer(Modifier.width(8.dp))
                FilledIconButton(
                    onClick = onSend,
                    enabled = !chatting && input.isNotBlank(),
                    modifier = Modifier.size(48.dp),
                    colors = IconButtonDefaults.filledIconButtonColors(
                        containerColor = MaterialTheme.colorScheme.primary,
                        contentColor = MaterialTheme.colorScheme.onPrimary,
                        disabledContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                        disabledContentColor = MaterialTheme.colorScheme.onSurfaceVariant,
                    ),
                ) {
                    if (chatting) {
                        CircularProgressIndicator(
                            Modifier.size(18.dp),
                            strokeWidth = 2.dp,
                            color = MaterialTheme.colorScheme.onPrimary,
                        )
                    } else {
                        Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = "发送")
                    }
                }
            }
        }
    }
}

@Composable
private fun MemoryInboxScreen(state: UiState, vm: MainViewModel) {
    Column(Modifier.fillMaxSize()) {
        Surface(color = MaterialTheme.colorScheme.surface) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    "记忆与待办",
                    style = MaterialTheme.typography.titleLarge,
                    color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.weight(1f),
                )
                IconButton(onClick = { vm.refresh() }, enabled = !state.busy) {
                    Icon(
                        Icons.Rounded.Refresh,
                        contentDescription = "刷新记忆",
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outline)

        Column(
            Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                MetricTile("待确认", state.drafts.size, Modifier.weight(1f))
                MetricTile("进行中", state.commitments.size, Modifier.weight(1f))
                MetricTile("记忆", state.memories.size, Modifier.weight(1f))
            }

            if (state.drafts.isNotEmpty()) {
                SectionGroup("待确认草稿") {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        state.drafts.forEach { draft ->
                            DraftCard(
                                draft,
                                onConfirm = { vm.confirmDraft(draft) },
                                onCancel = { vm.cancelDraft(draft) },
                            )
                        }
                    }
                }
            }

            if (state.commitments.isNotEmpty()) {
                SectionGroup("进行中的待办") {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        state.commitments.forEach { item ->
                            CommitmentCard(item, onComplete = { vm.completeCommitment(item.id) })
                        }
                    }
                }
            }

            SectionGroup("已保存记忆") {
                if (state.memories.isEmpty()) {
                    SurfaceCard {
                        Text(
                            "暂无记忆。可以在对话中发送「记住…」来保存常用信息或偏好。",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(18.dp),
                        )
                    }
                } else {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        state.memories.forEach { item ->
                            MemoryCard(item, onDelete = { vm.deleteMemory(item.id) })
                        }
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun MetricTile(label: String, count: Int, modifier: Modifier = Modifier) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
    ) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
            Text(
                "$count",
                style = MaterialTheme.typography.headlineMedium,
                color = MaterialTheme.colorScheme.onSurface,
            )
            Text(
                label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun DraftCard(item: DraftItem, onConfirm: () -> Unit, onCancel: () -> Unit) {
    SurfaceCard {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TagChip("待确认", MaterialTheme.colorScheme.primaryContainer, MaterialTheme.colorScheme.onPrimaryContainer)
                Text(
                    item.action,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Text(item.text, style = MaterialTheme.typography.bodyLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(onClick = onConfirm, shape = RoundedCornerShape(12.dp)) {
                    Text("确认执行")
                }
                OutlinedButton(onClick = onCancel, shape = RoundedCornerShape(12.dp)) {
                    Text("忽略")
                }
            }
        }
    }
}

@Composable
private fun CommitmentCard(item: CommitmentItem, onComplete: () -> Unit) {
    SurfaceCard {
        Row(
            Modifier.fillMaxWidth().padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(item.content, style = MaterialTheme.typography.bodyLarge)
                item.dueAtMs?.let {
                    Text(
                        "到期 ${formatTime(it)}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.width(10.dp))
            FilledTonalButton(onClick = onComplete, shape = RoundedCornerShape(12.dp)) {
                Icon(Icons.Rounded.CheckCircleOutline, contentDescription = null, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text("完成")
            }
        }
    }
}

@Composable
private fun MemoryCard(item: MemoryItem, onDelete: () -> Unit) {
    val isShort = item.layer == "short"
    SurfaceCard {
        Row(
            Modifier.fillMaxWidth().padding(start = 16.dp, top = 14.dp, bottom = 14.dp, end = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(item.content, style = MaterialTheme.typography.bodyMedium)
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    TagChip(
                        text = if (isShort) "短期" else "长期",
                        container = MaterialTheme.colorScheme.surfaceVariant,
                        content = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        "保留 ${(item.retention * 100).toInt()}% · 置信 ${(item.confidence * 100).toInt()}%",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            IconButton(onClick = onDelete) {
                Icon(
                    Icons.Rounded.DeleteOutline,
                    contentDescription = "删除记忆",
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun SettingsScreen(state: UiState, vm: MainViewModel, connected: Boolean) {
    val context = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    var showHighPrivilegeDialog by remember { mutableStateOf(false) }
    var confirmUnpair by remember { mutableStateOf(false) }
    var confirmDeleteAccount by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { tick++ }

    val notifGranted = remember(tick) {
        Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
    }
    val listenerGranted = remember(tick) {
        NotificationManagerCompat.getEnabledListenerPackages(context).contains(context.packageName)
    }
    val usageGranted = remember(tick) { hasUsageStatsAccess(context) }
    val activityGranted = remember(tick) {
        Build.VERSION.SDK_INT < Build.VERSION_CODES.Q ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.ACTIVITY_RECOGNITION) ==
            PackageManager.PERMISSION_GRANTED
    }
    val audioGranted = remember(tick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }
    val accessibilityEnabled = remember(tick) {
        CompanionAccessibilityService.isEnabled(context)
    }
    var screenRead by remember(tick) { mutableStateOf(AppGraph.settings.screenReadEnabled) }
    var audioEnabled by remember(tick) { mutableStateOf(AppGraph.settings.audioEnabled) }
    val highUntil = remember(tick) { AppGraph.settings.highPrivilegeUntilMs }
    val nowMs = System.currentTimeMillis()
    val highActive = highUntil > nowMs
    val remainingMinutes = ((highUntil - nowMs) / 60_000).coerceAtLeast(0)
    LaunchedEffect(highActive) {
        if (highActive) {
            delay(30_000)
            tick++
        }
    }

    Column(Modifier.fillMaxSize()) {
        Surface(color = MaterialTheme.colorScheme.surface) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    "设置",
                    style = MaterialTheme.typography.titleLarge,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outline)

        Column(
            Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            SectionGroup("连接状态") {
                SurfaceCard {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            StatusPill(connected, onlineText = "已连接", offlineText = "未连接")
                            Spacer(Modifier.weight(1f))
                            TextButton(onClick = { vm.refresh() }) { Text("刷新") }
                            TextButton(onClick = { vm.reconnect() }) { Text("重新连接") }
                        }
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        InfoLine("服务地址", state.serverUrl)
                        InfoLine("设备标识", state.deviceId)
                    }
                }
            }

            SectionGroup("通知与感知") {
                SurfaceCard {
                    Column {
                        PermissionRow(Icons.Rounded.Notifications, "通知权限", notifGranted, "授权") {
                            if (Build.VERSION.SDK_INT >= 33) {
                                permissionLauncher.launch(arrayOf(Manifest.permission.POST_NOTIFICATIONS))
                            }
                        }
                        RowDivider()
                        PermissionRow(Icons.Rounded.NotificationsActive, "通知使用权", listenerGranted, "去开启") {
                            openSettings(context, AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
                        }
                        RowDivider()
                        PermissionRow(Icons.Rounded.QueryStats, "使用情况访问", usageGranted, "去开启") {
                            openSettings(context, AndroidSettings.ACTION_USAGE_ACCESS_SETTINGS)
                        }
                        RowDivider()
                        PermissionRow(Icons.Rounded.DirectionsWalk, "身体活动识别", activityGranted, "授权") {
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                                permissionLauncher.launch(arrayOf(Manifest.permission.ACTIVITY_RECOGNITION))
                            }
                        }
                        RowDivider()
                        PermissionRow(Icons.Rounded.Mic, "麦克风权限", audioGranted, "授权") {
                            permissionLauncher.launch(arrayOf(Manifest.permission.RECORD_AUDIO))
                        }
                        RowDivider()
                        SwitchRow(
                            icon = Icons.Rounded.GraphicEq,
                            label = "环境音频能量",
                            description = if (audioGranted) {
                                "仅采集分贝能量，不保存或上传录音。"
                            } else {
                                "需要先授予麦克风权限。"
                            },
                            checked = audioEnabled,
                            enabled = audioGranted,
                            onCheckedChange = {
                                audioEnabled = it
                                AppGraph.settings.audioEnabled = it
                                CompanionService.refreshForeground(context)
                                tick++
                            },
                        )
                    }
                }
            }

            SectionGroup("辅助操作") {
                SurfaceCard {
                    Column {
                        PermissionRow(Icons.Rounded.AccessibilityNew, "无障碍服务", accessibilityEnabled, "去开启") {
                            openSettings(context, AndroidSettings.ACTION_ACCESSIBILITY_SETTINGS)
                        }
                        RowDivider()
                        SwitchRow(
                            icon = Icons.Rounded.ScreenshotMonitor,
                            label = "读取屏幕文字",
                            description = if (accessibilityEnabled) {
                                "仅读取当前界面可见文字；密码框自动跳过。"
                            } else {
                                "需要先开启无障碍服务。"
                            },
                            checked = screenRead,
                            enabled = accessibilityEnabled,
                            onCheckedChange = {
                                screenRead = it
                                AppGraph.settings.screenReadEnabled = it
                                tick++
                            },
                        )
                        RowDivider()
                        SwitchRow(
                            icon = Icons.Rounded.AdminPanelSettings,
                            label = "高权限模式（免确认）",
                            description = if (highActive) {
                                "已开启，约 $remainingMinutes 分钟后自动失效。"
                            } else {
                                "30 分钟内自动执行操作，不再逐次确认。"
                            },
                            checked = highActive,
                            enabled = accessibilityEnabled,
                            onCheckedChange = { enabled ->
                                if (enabled) showHighPrivilegeDialog = true
                                else {
                                    AppGraph.settings.disableHighPrivilege()
                                    tick++
                                }
                            },
                        )
                    }
                }
                Text(
                    "支付、银行、系统设置、密码管理器和密码框始终拦截。",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 4.dp),
                )
            }

            SectionGroup("账户管理") {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(
                        onClick = { confirmUnpair = true },
                        shape = RoundedCornerShape(14.dp),
                        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                    ) {
                        Text("解除配对", color = MaterialTheme.colorScheme.onSurface)
                    }
                    OutlinedButton(
                        onClick = { confirmDeleteAccount = true },
                        shape = RoundedCornerShape(14.dp),
                        border = BorderStroke(1.dp, MaterialTheme.colorScheme.error.copy(alpha = 0.5f)),
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                    ) {
                        Text("注销账户（30 天冷静期）", color = MaterialTheme.colorScheme.error)
                    }
                }
            }
            Spacer(Modifier.height(16.dp))
        }
    }

    if (showHighPrivilegeDialog) {
        AlertDialog(
            onDismissRequest = { showHighPrivilegeDialog = false },
            title = { Text("开启高权限模式？") },
            text = {
                Text(
                    "开启后 30 分钟内，系统将自动执行打开应用、点击、输入、滑动等操作，" +
                        "不再逐次确认。支付、银行、系统设置与密码框仍会被拦截。"
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    AppGraph.settings.enableHighPrivilege()
                    showHighPrivilegeDialog = false
                    tick++
                }) { Text("确认开启") }
            },
            dismissButton = {
                TextButton(onClick = { showHighPrivilegeDialog = false }) { Text("取消") }
            },
        )
    }

    if (confirmUnpair) {
        AlertDialog(
            onDismissRequest = { confirmUnpair = false },
            title = { Text("解除配对？") },
            text = { Text("本机将断开连接，需要重新输入配对令牌才能继续使用。") },
            confirmButton = {
                TextButton(onClick = {
                    vm.unpair()
                    confirmUnpair = false
                }) { Text("解除", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = {
                TextButton(onClick = { confirmUnpair = false }) { Text("取消") }
            },
        )
    }

    if (confirmDeleteAccount) {
        AlertDialog(
            onDismissRequest = { confirmDeleteAccount = false },
            title = { Text("确认注销账户？") },
            text = { Text("账户将立即进入 30 天冷静期并拒绝所有访问，期满后物理删除全部记忆、画像与日志。") },
            confirmButton = {
                TextButton(onClick = {
                    vm.deleteAccount()
                    confirmDeleteAccount = false
                }) { Text("确认注销", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = {
                TextButton(onClick = { confirmDeleteAccount = false }) { Text("取消") }
            },
        )
    }
}

@Composable
private fun SectionGroup(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            title,
            style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(horizontal = 4.dp),
        )
        content()
    }
}

@Composable
private fun SurfaceCard(content: @Composable () -> Unit) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        elevation = CardDefaults.cardElevation(defaultElevation = 0.dp),
    ) {
        content()
    }
}

@Composable
private fun StatusPill(ok: Boolean, onlineText: String, offlineText: String) {
    val dotColor = if (ok) StatusGreen else StatusAmber
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(7.dp).background(dotColor, CircleShape))
        Spacer(Modifier.width(6.dp))
        Text(
            if (ok) onlineText else offlineText,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            fontWeight = FontWeight.Medium,
        )
    }
}

@Composable
private fun TagChip(text: String, container: Color, content: Color) {
    Surface(color = container, shape = RoundedCornerShape(8.dp)) {
        Text(
            text,
            style = MaterialTheme.typography.labelSmall,
            color = content,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
        )
    }
}

@Composable
private fun InfoLine(label: String, value: String) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            label,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(76.dp),
        )
        Text(
            value,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}

@Composable
private fun PermissionRow(
    icon: ImageVector,
    label: String,
    granted: Boolean,
    actionLabel: String,
    onAction: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconBadge(icon, active = granted)
        Spacer(Modifier.width(12.dp))
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        if (granted) {
            TagChip(
                text = "已开启",
                container = StatusGreen.copy(alpha = 0.12f),
                content = StatusGreen,
            )
        } else {
            TextButton(onClick = onAction) { Text(actionLabel) }
        }
    }
}

@Composable
private fun SwitchRow(
    icon: ImageVector,
    label: String,
    description: String,
    checked: Boolean,
    enabled: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconBadge(icon, active = checked)
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(label, style = MaterialTheme.typography.bodyMedium)
            Text(
                description,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.width(10.dp))
        Switch(checked = checked, enabled = enabled, onCheckedChange = onCheckedChange)
    }
}

@Composable
private fun IconBadge(icon: ImageVector, active: Boolean) {
    Box(
        Modifier
            .size(34.dp)
            .clip(RoundedCornerShape(10.dp))
            .background(
                if (active) MaterialTheme.colorScheme.primaryContainer
                else MaterialTheme.colorScheme.surfaceVariant
            ),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            icon,
            contentDescription = null,
            tint = if (active) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.size(18.dp),
        )
    }
}

@Composable
private fun RowDivider() {
    HorizontalDivider(
        color = MaterialTheme.colorScheme.outlineVariant,
        modifier = Modifier.padding(start = 62.dp, end = 16.dp),
    )
}

private fun hasUsageStatsAccess(context: Context): Boolean {
    val appOps = context.getSystemService(AppOpsManager::class.java)
    val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        appOps.unsafeCheckOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(),
            context.packageName,
        )
    } else {
        @Suppress("DEPRECATION")
        appOps.checkOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(),
            context.packageName,
        )
    }
    return mode == AppOpsManager.MODE_ALLOWED
}

private fun openSettings(context: Context, action: String) {
    runCatching {
        context.startActivity(Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }.onFailure {
        Toast.makeText(context, "打不开系统设置", Toast.LENGTH_SHORT).show()
    }
}
