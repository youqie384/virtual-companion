package com.vc.companion.ui

import android.Manifest
import android.app.AppOpsManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Process
import android.provider.Settings
import android.text.format.DateUtils
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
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
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Chat
import androidx.compose.material.icons.filled.Explore
import androidx.compose.material.icons.filled.MenuBook
import androidx.compose.material.icons.filled.Send
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.vc.companion.AppGraph
import com.vc.companion.MainViewModel
import com.vc.companion.UiState
import com.vc.companion.core.ChatMessage
import com.vc.companion.core.CommitmentItem
import com.vc.companion.core.DiscoveryView
import com.vc.companion.core.DraftItem
import com.vc.companion.core.EvaluationView
import com.vc.companion.core.MemoryItem
import com.vc.companion.core.SignalView
import com.vc.companion.core.StatusView
import com.vc.companion.probe.ProbeStatus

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
        Surface(Modifier.fillMaxSize()) {
            when {
                !state.paired -> SetupScreen(state, vm)
                !state.onboardingDone -> OnboardingScreen(state, vm)
                else -> MainScreen(state, vm)
            }
        }
    }
}

@Composable
private fun SetupScreen(state: UiState, vm: MainViewModel) {
    var server by remember(state.serverUrl) { mutableStateOf(state.serverUrl) }
    var token by remember { mutableStateOf("") }
    Column(
        Modifier
            .fillMaxSize()
            .safeDrawingPadding()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("她", style = MaterialTheme.typography.displayMedium, fontWeight = FontWeight.Light)
        Text(
            "一个心智，一具身体。先把她接到这台手机上。",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        OutlinedTextField(
            value = server,
            onValueChange = {
                server = it
                vm.setServerUrl(it)
            },
            label = { Text("心智服务地址") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = token,
            onValueChange = { token = it },
            label = { Text("配对令牌") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Button(
            onClick = { vm.pair(token) },
            enabled = !state.busy,
            modifier = Modifier.fillMaxWidth(),
        ) {
            if (state.busy) {
                CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                Spacer(Modifier.width(8.dp))
            }
            Text("配对并开始")
        }
        state.pairingStatus?.let {
            Text(it, color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodySmall)
        }
        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("怎么拿到配对令牌", fontWeight = FontWeight.Medium)
                Text(
                    "在电脑的 virtual-companion 目录运行：\n" +
                        "../.venv/bin/python -m mind.app.cli session\n\n" +
                        "把输出的 token 填到上面，再运行：\n" +
                        "../.venv/bin/python -m mind.app.cli confirm <session_id>",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        Text(
            "设备标识：${state.deviceId}",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            "开发期说明：模拟器通过 10.0.2.2 访问本机；HTTP/MQTT 均为明文，仅限本机调试。",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun OnboardingScreen(state: UiState, vm: MainViewModel) {
    var name by remember { mutableStateOf("") }
    var goals by remember { mutableStateOf("") }
    var style by remember { mutableStateOf("gentle") }
    var boundaries by remember { mutableStateOf("") }
    Column(
        Modifier
            .fillMaxSize()
            .safeDrawingPadding()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text("先认识一下", style = MaterialTheme.typography.headlineMedium)
        Text(
            "这几句只用来建立最初的画像。之后她靠你的反应慢慢校准，不需要你反复解释。",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        OutlinedTextField(
            value = name,
            onValueChange = { name = it },
            label = { Text("希望你叫她什么（也可问你怎么称呼）") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Text("她说话的默认风格", style = MaterialTheme.typography.labelLarge)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("gentle" to "温柔", "concise" to "克制", "playful" to "活泼").forEach { (key, label) ->
                FilterChip(
                    selected = style == key,
                    onClick = { style = key },
                    label = { Text(label) },
                )
            }
        }
        OutlinedTextField(
            value = goals,
            onValueChange = { goals = it },
            label = { Text("最近最在意的一件事") },
            modifier = Modifier.fillMaxWidth(),
            minLines = 2,
        )
        OutlinedTextField(
            value = boundaries,
            onValueChange = { boundaries = it },
            label = { Text("哪些时候不希望被打扰") },
            modifier = Modifier.fillMaxWidth(),
            minLines = 2,
        )
        Button(
            onClick = {
                vm.completeOnboarding(
                    mapOf(
                        "name" to name,
                        "persona" to style,
                        "tone" to style,
                        "rhythm" to "concise",
                        "goals" to goals,
                        "boundaries" to boundaries,
                    )
                )
            },
            enabled = !state.busy,
            modifier = Modifier.fillMaxWidth(),
        ) {
            if (state.busy) {
                CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                Spacer(Modifier.width(8.dp))
            }
            Text("开始相处")
        }
        Text(
            "她只做启发式判断，不做心理或医学评估；主动说话有每日预算，拒绝会立刻降频。",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun MainScreen(state: UiState, vm: MainViewModel) {
    var tab by remember { mutableIntStateOf(0) }
    LaunchedEffect(tab) {
        if (tab == 2) vm.refresh()
    }
    val connected = state.status?.devices?.any { it.id == state.deviceId && it.presence == "online" } == true
    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("她", fontWeight = FontWeight.Medium)
                        Text(
                            if (connected) "心智在线" else "连接中…",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
            )
        },
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = tab == 0,
                    onClick = { tab = 0 },
                    icon = { Icon(Icons.Default.Chat, contentDescription = null) },
                    label = { Text("对话") },
                )
                NavigationBarItem(
                    selected = tab == 1,
                    onClick = { tab = 1 },
                    icon = { Icon(Icons.Default.Explore, contentDescription = null) },
                    label = { Text("发现") },
                )
                NavigationBarItem(
                    selected = tab == 2,
                    onClick = { tab = 2 },
                    icon = { Icon(Icons.Default.MenuBook, contentDescription = null) },
                    label = { Text("记忆") },
                )
                NavigationBarItem(
                    selected = tab == 3,
                    onClick = { tab = 3 },
                    icon = { Icon(Icons.Default.Settings, contentDescription = null) },
                    label = { Text("状态") },
                )
            }
        },
    ) { padding ->
        Box(Modifier.padding(padding)) {
            when (tab) {
                0 -> ChatScreen(state, vm)
                1 -> DiscoveryScreen(state, vm)
                2 -> MemoryScreen(state, vm)
                else -> StatusScreen(state, vm)
            }
        }
    }
}

@Composable
private fun ChatScreen(state: UiState, vm: MainViewModel) {
    var input by remember { mutableStateOf("") }
    val listState = rememberLazyListState()
    LaunchedEffect(state.messages.size) {
        if (state.messages.isNotEmpty()) listState.animateScrollToItem(state.messages.lastIndex)
    }
    Column(Modifier.fillMaxSize()) {
        if (state.messages.isEmpty()) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(
                    "还没有对话。\n先和她说句话，或等她根据处境主动开口。",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } else {
            LazyColumn(
                state = listState,
                modifier = Modifier.weight(1f).fillMaxWidth(),
                contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(state.messages) { message -> MessageBubble(message) }
            }
        }
        HorizontalDivider()
        Row(
            Modifier.fillMaxWidth().padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = input,
                onValueChange = { input = it },
                placeholder = { Text("说点什么…") },
                modifier = Modifier.weight(1f),
                maxLines = 4,
            )
            Spacer(Modifier.width(8.dp))
            IconButton(
                onClick = {
                    vm.sendMessage(input)
                    input = ""
                },
                enabled = !state.chatting && input.isNotBlank(),
            ) {
                if (state.chatting) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                } else {
                    Icon(Icons.Default.Send, contentDescription = "发送")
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
    ) {
        Surface(
            color = if (isUser) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceVariant,
            shape = RoundedCornerShape(
                topStart = 16.dp,
                topEnd = 16.dp,
                bottomStart = if (isUser) 16.dp else 4.dp,
                bottomEnd = if (isUser) 4.dp else 16.dp,
            ),
            modifier = Modifier.widthIn(max = 300.dp),
        ) {
            Text(
                message.content,
                modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                style = MaterialTheme.typography.bodyMedium,
                color = if (isUser) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface,
            )
        }
    }
}

@Composable
private fun MemoryScreen(state: UiState, vm: MainViewModel) {
    var pendingDelete by remember { mutableStateOf<MemoryItem?>(null) }
    val canDelete = !AppGraph.settings.userToken.isNullOrBlank()

    Column(
        Modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("她记住的事", style = MaterialTheme.typography.titleMedium)
        Text(
            "记忆只存在你的账户里，可逐条删除。删除是最小化的：原文不会进入评测或分析表。",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (!canDelete) {
            Text(
                "当前是旧配对凭据，只能查看。重新配对后会获得用户会话，届时可删除单条记忆。",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary,
            )
        }
        LazyColumn(
            modifier = Modifier.weight(1f).fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (state.drafts.isNotEmpty()) {
                item { SectionTitle("待确认草稿") }
                items(state.drafts, key = { "draft:${it.id}" }) { draft ->
                    DraftCard(
                        draft,
                        canAct = canDelete,
                        onConfirm = { vm.confirmDraft(draft) },
                        onCancel = { vm.cancelDraft(draft) },
                    )
                }
            }
            if (state.commitments.isNotEmpty()) {
                item { SectionTitle("待办承诺") }
                items(state.commitments, key = { "commitment:${it.id}" }) { commitment ->
                    CommitmentCard(commitment, canComplete = canDelete,
                        onComplete = { vm.completeCommitment(commitment.id) })
                }
            }
            item { SectionTitle("记忆") }
            if (state.memories.isEmpty()) {
                item {
                    Text(
                        "还没有记忆。\n多聊几次，或完成入驻问卷后，这里会出现她记得的事。",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            } else {
                items(state.memories, key = { "memory:${it.id}" }) { memory ->
                    Card {
                        Row(
                            Modifier.fillMaxWidth().padding(12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(memory.content, style = MaterialTheme.typography.bodyMedium)
                                Text(
                                    "${memory.kind} · " + DateUtils.getRelativeTimeSpanString(memory.createdAtMs),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            if (canDelete) {
                                TextButton(onClick = { pendingDelete = memory }) { Text("删除") }
                            } else {
                                Text(
                                    "只读",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }
            }
        }
        OutlinedButton(onClick = { vm.refresh() }, modifier = Modifier.fillMaxWidth()) {
            Text("刷新记忆")
        }
    }

    pendingDelete?.let { memory ->
        AlertDialog(
            onDismissRequest = { pendingDelete = null },
            title = { Text("删除这条记忆？") },
            text = { Text(memory.content) },
            confirmButton = {
                TextButton(onClick = {
                    vm.deleteMemory(memory.id)
                    pendingDelete = null
                }) { Text("删除") }
            },
            dismissButton = {
                TextButton(onClick = { pendingDelete = null }) { Text("取消") }
            },
        )
    }
}

@Composable
private fun DraftCard(item: DraftItem, canAct: Boolean, onConfirm: () -> Unit, onCancel: () -> Unit) {
    val actionLabel = when (item.action) {
        "commitment.create", "remind.schedule" -> "提醒"
        "todo.create" -> "待办"
        else -> "动作"
    }
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(item.text, style = MaterialTheme.typography.bodyMedium)
            Text(
                "草稿 · $actionLabel · " +
                    DateUtils.getRelativeTimeSpanString(item.expiresAtMs, System.currentTimeMillis(),
                        DateUtils.MINUTE_IN_MILLIS) + " 过期",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (canAct) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = onConfirm) { Text("确认执行") }
                    TextButton(onClick = onCancel) { Text("取消") }
                }
            } else {
                Text(
                    "只读 · 重新配对后可确认",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun CommitmentCard(item: CommitmentItem, canComplete: Boolean, onComplete: () -> Unit) {
    val due = item.dueAtMs?.let {
        DateUtils.getRelativeTimeSpanString(it, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS)
    } ?: "未定时间"
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
        Row(
            Modifier.fillMaxWidth().padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(item.content, style = MaterialTheme.typography.bodyMedium)
                Text(
                    "承诺 · $due",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (canComplete) {
                TextButton(onClick = onComplete) { Text("完成") }
            } else {
                Text(
                    "只读",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun DiscoveryScreen(state: UiState, vm: MainViewModel) {
    val discovery = state.discovery
    var renameTarget by remember { mutableStateOf<String?>(null) }
    var renameText by remember { mutableStateOf("") }

    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("她发现了什么", style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.weight(1f))
                TextButton(onClick = { vm.refresh() }) { Text("刷新") }
            }
        }
        item {
            Text(
                discovery?.note ?: "还没有足够的数据。先让她观察一段时间。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (discovery != null && discovery.signals.isEmpty() && discovery.candidates.isEmpty()) {
            item { EmptyHint("信号发现需要至少两周反馈；当前先用人工先验特征。") }
        }
        state.evaluation?.let { evaluation ->
            item { SectionTitle("主动开口评测") }
            item { EvaluationCard(evaluation) }
            item {
                Text(
                    "说明：NR 由长期静默样本累积，样本越多 accuracy / 误报率会越显得好看；" +
                        "请优先看 Precision / Recall 与闸值曲线。",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } ?: item {
            EmptyHint("评测样本还不够。等她按策略主动开口几次、你给出反馈后，这里会出现 CD / FA / MN / NR 四象限。")
        }
        if (discovery != null && discovery.signals.isNotEmpty()) {
            item { SectionTitle("生效中的信号") }
            items(discovery.signals) { signal -> SignalCard(signal, active = true) }
        }
        if (discovery != null && discovery.candidates.isNotEmpty()) {
            item { SectionTitle("候选（未生效）") }
            items(discovery.candidates) { signal -> SignalCard(signal, active = false) }
        }
        if (discovery != null && discovery.policies.isNotEmpty()) {
            item { SectionTitle("处境与表达策略") }
            items(discovery.policies) { policy ->
                Card {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                policy.label.ifBlank { "未命名处境" },
                                style = MaterialTheme.typography.titleSmall,
                            )
                            Spacer(Modifier.weight(1f))
                            TextButton(onClick = {
                                renameTarget = policy.situationId
                                renameText = policy.label
                            }) { Text("命名") }
                        }
                        Text(
                            "主动性 ${"%.2f".format(policy.weight)} · 样本 ${policy.sampleCount} · " +
                                "偏好 ${policy.channel}/${policy.tone}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        LinearProgressIndicator(
                            progress = policy.weight.toFloat().coerceIn(0f, 1f),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
        }
        item {
            Text(
                "只读透明窗。权重、样本数与生效时间都可以在这里看到，但不会要求你逐条确认。",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }

    renameTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { renameTarget = null },
            title = { Text("给这段处境命名") },
            text = {
                OutlinedTextField(
                    value = renameText,
                    onValueChange = { renameText = it },
                    label = { Text("比如：周三晚上的加班") },
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    vm.renameSituation(target, renameText)
                    renameTarget = null
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { renameTarget = null }) { Text("取消") } },
        )
    }
}

@Composable
private fun EvaluationCard(view: EvaluationView) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                EvalMetric("Precision", view.precision)
                EvalMetric("Recall", view.recall)
                EvalMetric("F1", view.f1)
            }
            LinearProgressIndicator(
                progress = view.f1.toFloat().coerceIn(0f, 1f),
                modifier = Modifier.fillMaxWidth(),
            )
            Text(
                "CD ${view.cd} · FA ${view.fa} · MN ${view.mn} · NR ${view.nr}",
                style = MaterialTheme.typography.bodySmall,
            )
            Text(
                "开口闸值 ${"%.2f".format(view.gate)} · 增量评测 · " +
                    "误报率 ${"%.0f".format(view.falseAlarmRate * 100)}%",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (view.cd + view.fa < 8) {
                Text(
                    "样本不足 8 个提案，闸值暂不调整。",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
            Text(
                "口径对齐 ProactiveAgent 的 ProactiveBench；标签来自用户反馈与对话代理，不是人工标注。",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun EvalMetric(label: String, value: Double) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text("${"%.0f".format(value * 100)}%", style = MaterialTheme.typography.titleMedium)
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun SignalCard(signal: SignalView, active: Boolean) {
    Card {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(signal.signature, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(
                if (active) {
                    "权重 ${"%.2f".format(signal.weight)} · 样本 ${signal.sampleCount} · 已生效"
                } else {
                    "训练窗 lift ${"%.2f".format(signal.weight)} · 支持 ${signal.sampleCount} · ${signal.status}"
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (active) {
                LinearProgressIndicator(
                    progress = (signal.weight / 0.2).toFloat().coerceIn(0f, 1f),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(text, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 8.dp))
}

@Composable
private fun EmptyHint(text: String) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)) {
        Text(
            text,
            Modifier.padding(16.dp),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun StatusScreen(state: UiState, vm: MainViewModel) {
    val context = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    var probeTick by remember { mutableIntStateOf(0) }
    var confirmDeleteAccount by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { tick++ }

    val usageGranted = remember(tick) { hasUsageAccess(context) }
    val listenerGranted = remember(tick) { hasNotificationListener(context) }
    val activityGranted = remember(tick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACTIVITY_RECOGNITION) ==
            PackageManager.PERMISSION_GRANTED
    }
    val notifGranted = remember(tick) {
        Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
    }
    val audioGranted = remember(tick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("连接与权限", style = MaterialTheme.typography.titleLarge)
        Text(
            "特殊访问无法批量授予，需要逐项开启。开发期也可用 adb 授权（见 README）。",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        PermissionRow("使用情况访问", usageGranted, "去开启") {
            openSettings(context, Settings.ACTION_USAGE_ACCESS_SETTINGS)
        }
        PermissionRow("通知使用权", listenerGranted, "去开启") {
            openSettings(context, Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
        }
        PermissionRow("活动识别", activityGranted, "授权") {
            permissionLauncher.launch(arrayOf(Manifest.permission.ACTIVITY_RECOGNITION))
        }
        PermissionRow("通知权限", notifGranted, "授权") {
            if (Build.VERSION.SDK_INT >= 33) {
                permissionLauncher.launch(arrayOf(Manifest.permission.POST_NOTIFICATIONS))
            }
        }
        PermissionRow("麦克风（可选）", audioGranted, "授权") {
            permissionLauncher.launch(arrayOf(Manifest.permission.RECORD_AUDIO))
        }
        PermissionRow("电池优化豁免（不保证常驻）", false, "设置") {
            openSettings(context, Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
        }

        HorizontalDivider()
        Text("操作权限", style = MaterialTheme.typography.titleMedium)
        val accessibilityEnabled = remember(tick) {
            com.vc.companion.sensors.CompanionAccessibilityService.isEnabled(context)
        }
        PermissionRow("无障碍服务（操作手机）", accessibilityEnabled, "去开启") {
            openSettings(context, Settings.ACTION_ACCESSIBILITY_SETTINGS)
        }
        var screenRead by remember(tick) { mutableStateOf(AppGraph.settings.screenReadEnabled) }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text("读取屏幕文字", style = MaterialTheme.typography.bodyMedium)
                Text(
                    if (accessibilityEnabled) "只读当前界面可见文字；密码框不读取。"
                    else "需要先开启无障碍服务。",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Switch(
                checked = screenRead,
                enabled = accessibilityEnabled,
                onCheckedChange = {
                    screenRead = it
                    AppGraph.settings.screenReadEnabled = it
                    tick++
                },
            )
        }
        Text(
            "可执行：打开应用、点击文字、输入、滑动、返回/主页/多任务。支付/银行类应用与密码框默认拦截，每次执行都需要你确认。",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        HorizontalDivider()
        val probeStatuses = remember(tick, probeTick) { AppGraph.probes?.statuses() ?: emptyList() }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("感知探针", style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.weight(1f))
            TextButton(onClick = { probeTick++ }) { Text("刷新") }
        }
        if (probeStatuses.isEmpty()) {
            Text(
                "服务未启动，探针未注册。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            probeStatuses.forEach { status ->
                ProbeRow(status) { enabled ->
                    AppGraph.probes?.setEnabled(status.id, enabled)
                    probeTick++
                }
            }
            Text(
                "探针清单来自注册表；能力清单与远端 ConfigUpdate 都以此为准。",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        HorizontalDivider()
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { vm.startService() }) { Text("启动采集") }
            OutlinedButton(onClick = { vm.stopService() }) { Text("停止") }
        }

        HorizontalDivider()
        Text("她现在怎么看", style = MaterialTheme.typography.titleMedium)
        val status = state.status
        if (status == null) {
            Text("暂无状态，点下面刷新。", style = MaterialTheme.typography.bodySmall)
        } else {
            MindMetrics(status)
            Spacer(Modifier.height(4.dp))
            Text(
                "今日主动预算 ${status.budgetUsed}/${status.budgetCap} · 处境 ${status.situationCount} 个 · " +
                    "特征版本 ${status.featuresVersion}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                "预测提前量 ${"%.0f".format(status.predictionRatio * 100)}% · " +
                    "状态突变 ${status.predictionMutations} 次（近 7 天）",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            status.devices.forEach { device ->
                Text(
                    "设备 ${device.id} · ${device.presence} · ${device.formFactor}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { vm.refresh() }) { Text("刷新") }
        }
        OutlinedButton(onClick = { vm.unpair() }) { Text("解除配对") }
        OutlinedButton(onClick = { confirmDeleteAccount = true }) {
            Text("注销账户", color = MaterialTheme.colorScheme.error)
        }

        Spacer(Modifier.height(8.dp))
        Text(
            "设备：${state.deviceId}\n服务：${state.serverUrl}",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            "模拟器能验证协议与功能；后台存活、耗电、弱网与 OEM 杀进程无法在此验证，已列入风险表。",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }

    if (confirmDeleteAccount) {
        AlertDialog(
            onDismissRequest = { confirmDeleteAccount = false },
            title = { Text("注销账户？") },
            text = {
                Text(
                    "账户会进入 30 天冷静期，期满后物理删除事件、处境、策略、记忆与评测数据。" +
                        "本机将立即解除配对。"
                )
            },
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
private fun MindMetrics(status: StatusView) {
    val mind = status.state ?: return
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        MetricRow("精力", mind.energy)
        MetricRow("社交电量", mind.socialBattery)
        MetricRow("认知负载", mind.cognitiveLoad)
        Text(
            "状态：${when (mind.availability) {
                "open" -> "适合说话"
                "cautious" -> "谨慎，先别打扰太多"
                "resting" -> "休息中"
                else -> mind.availability
            }} · 置信度 ${"%.2f".format(mind.confidence)}",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun MetricRow(label: String, value: Double) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.width(72.dp), style = MaterialTheme.typography.bodySmall)
        LinearProgressIndicator(
            progress = value.toFloat().coerceIn(0f, 1f),
            modifier = Modifier.weight(1f),
        )
        Spacer(Modifier.width(8.dp))
        Text("${"%.2f".format(value)}", style = MaterialTheme.typography.labelSmall)
    }
}

@Composable
private fun ProbeRow(status: ProbeStatus, onToggle: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(status.capabilities.joinToString(" + "), style = MaterialTheme.typography.bodyMedium)
            Text(
                probeStateLine(status),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            status.error?.let {
                Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
            }
        }
        Switch(checked = status.enabled, onCheckedChange = onToggle)
    }
}

private fun probeStateLine(status: ProbeStatus): String {
    val state = when {
        !status.enabled -> "已关闭"
        status.pausedByPolicy -> "低电量暂停"
        status.error != null -> "不可用"
        status.running -> "运行中"
        else -> "已停止"
    }
    val last = if (status.lastEventMs == 0L) {
        "暂无事件"
    } else {
        val seconds = ((System.currentTimeMillis() - status.lastEventMs) / 1000).coerceAtLeast(0)
        when {
            seconds < 60 -> "${seconds}s 前"
            seconds < 3600 -> "${seconds / 60}m 前"
            else -> "${seconds / 3600}h 前"
        }
    }
    return "$state · 最近事件 $last"
}

@Composable
private fun PermissionRow(
    label: String,
    granted: Boolean,
    actionLabel: String,
    onAction: () -> Unit,
) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box(
            Modifier
                .size(8.dp)
                .background(if (granted) Color(0xFF7BC67E) else Color(0xFFD98C8C), CircleShape)
        )
        Spacer(Modifier.width(10.dp))
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        if (!granted) {
            TextButton(onClick = onAction) { Text(actionLabel) }
        } else {
            Text("已开启", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

private fun hasUsageAccess(context: Context): Boolean {
    val appOps = context.getSystemService(AppOpsManager::class.java) ?: return false
    val mode = appOps.unsafeCheckOpNoThrow(
        AppOpsManager.OPSTR_GET_USAGE_STATS,
        Process.myUid(),
        context.packageName,
    )
    return mode == AppOpsManager.MODE_ALLOWED
}

private fun hasNotificationListener(context: Context): Boolean {
    return NotificationManagerCompat.getEnabledListenerPackages(context).contains(context.packageName)
}

private fun openSettings(context: Context, action: String) {
    runCatching {
        context.startActivity(Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }.onFailure {
        Toast.makeText(context, "打不开系统设置", Toast.LENGTH_SHORT).show()
    }
}
