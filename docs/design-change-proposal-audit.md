# 审计报告：design-change-proposal.md v1.0（AWARE 式探针架构与 ProactiveAgent 评测回路）

| 项 | 内容 |
|---|---|
| 文档版本 | v1.1（追加复审记录，审计关闭） |
| 日期 | 2026-12-04 |
| 审计对象 | [design-change-proposal.md](./design-change-proposal.md) v1.4（状态：已复审通过） |
| 基线文档 | [technical-design.md](./technical-design.md) v2.1、[technical-design-audit.md](./technical-design-audit.md) |
| 审计方法 | code-review 技能双轴并行评审的适配版：工作区无 git 历史，改为"文档声明 vs 工作区代码"逐条对抗性核实；5 个分角色子智能体（C1 事实 / C2 事实 / 学习回路动力学 / 安全隐私 / 一致性回滚）+ 协调者独立验证 |
| 独立验证 | venv 实跑 pytest（复审 37 passed）；只读查询 `data/mind.db`；核对模拟器行为与截图；对全部 HIGH 发现复核代码原文 |
| 审计结论 | **复审通过，审计关闭**（见附录 C） |
| 发现统计 | CRITICAL 0 ／ HIGH 6 ／ MEDIUM 12 ／ LOW 9 ／ 观察 1 |

> 口径说明：本报告区分**实测证据**（测试输出、数据库查询、截图、代码原文）与**模型分析**（稳态推演等）。后者在文中明确标注。代码引用格式为 `文件:行号`，Android 根为 `virtual-companion/android/app/src/main/java/com/vc/companion/`，心智根为 `virtual-companion/mind/`。

---

## 0. 结论摘要

提案文档质量高：参数表、协议/迁移不变性、隐私核心声明、验证记录**基本属实**（见 §2）。不予批准的原因集中在五类未披露或声称不实的问题：

1. **隐私开关失效**：notif 探针禁用后仍持续上报（HIGH-1）；
2. **注销残留**：purge 清单漏两张新表与 eval kv 键，evaluation_runs 无 TTL 永久残留（HIGH-2）；
3. **弱鉴权放大器**：`POST /api/v1/dev/evaluation` 持设备 token 即可绕过防抖反复调闸（HIGH-3），叠加既有硬编码默认 token（HIGH-4）；
4. **回滚声称不实**：C1 代码回滚无来源（无 git、无备份、原采集器源码已不存在）（HIGH-5）；
5. **评测回路动力学不称职**：FA 系统性偏差 → 闸值单向棘轮 → 样本饥饿冻结，无探索/对照/回退，且对同一 14 天窗重复计罚（HIGH-6）。

阻断项 = 6 项 HIGH + MED-5/6/7/8；另有已披露但上线前必须兑现的生产阻断项（§4.3）。修复后复审；文档修订清单见 §6。

---

## 1. 审计范围与限制

- **覆盖**：提案 §1–§11 全部声明；§1.2 五个优先审计点；§8 九项检查清单；§10 文件清单对应代码。
- **Android 侧为静态代码审计 + 截图证据**：未编译、未真机运行。低电量策略的功耗收益文档自认需真机验证（ADR P3），本审计不背书。
- **无 git 历史**：无法 diff，"夹带检查"以现状代码对照设计文档事件/端点/UI 全集完成；"未新增权限"无法对基线完全核验（无 VCS），以 Manifest 现状对照设计 §5.2 清单替代。
- **动力学稳态推演为模型分析**（§3 点 1/3），基于已验证的代码机制与真实参数构造，非现网实测。

---

## 2. 验证属实的声明（审计基线）

| 声明 | 结论 | 证据 |
|---|---|---|
| §6 Python 测试 14 项通过（含 5 项新增评测测试） | ✅ 实跑 | `.venv/bin/python -m pytest mind/tests/test_mind.py` → 14 passed；评测测试：`test_policy_logs_below_gate_decision`、`test_evaluation_confusion_matrix`、`test_evaluation_raises_gate_on_false_alarms`、`test_evaluation_lowers_gate_on_missed_needs`、`test_evaluation_ignores_budget_silence` |
| §6 冒烟 CD=5/FA=3/MN=3/NR=5 → P/R/F1=0.625、闸值保持 0.30 | ✅ 实测 | `evaluation_runs` 两行快照逐字吻合；`details_json.situation_stats={sit_default:{cd:5,fa:3,n:8}}` |
| §6 真实决策留痕 below_gate / intent_created | ✅ 实测 | `policy_decisions` 21 行：below_gate×8、intent_created×10、probability_gate×3 |
| §6 采集回归 358 条 | ✅ 合理 | 现 events=369（持续采集，文档为快照值） |
| §3.6 参数表全部数值 | ✅ 精确一致 | evaluation.py:20-28（窗口/归因/最小样本/默认/范围/步长/防抖）、:188-194（上调/下调条件）、:250-265（处境降权/加权） |
| §3.2 指标五公式 | ✅ | evaluation.py:42-59；分母为零返回 0.0（:38-39，文档未写明，建议补） |
| §3.3 MN 归因最近一次静默 ≤15min、set 去重 | ✅ | evaluation.py:176-182 |
| §3.3 排除四类静默 | ✅ 当前等价 | 白名单 `("below_gate","probability_gate")`（evaluation.py:30）的补集恰为文档黑名单四项；policy.decide 全部 silent reason 共 6 种，无第三种（隐患见 LOW-8） |
| §3.4 两表字段/索引、30 天清理、evaluation_runs 无清理 | ✅ | 002_evaluation.sql:4-21,24-45；runtime.py:207-209（每小时维护）；全库无 evaluation_runs 的 DELETE |
| §1.1/§5 协议不变、迁移只增不改、forward-only、重启自动执行 | ✅ | 002 仅 CREATE TABLE/INDEX IF NOT EXISTS；db.py:24-49；proto 字段号/主题/Ack/presence 与设计 §3 逐一一致；ConfigUpdate 消费不构成协议变更 |
| §4 无新增出机数据；details_json 无消息正文 | ✅ 逐字段 | evaluation.py:205-215 仅窗口常量/gate_reason/计数/按 situation 的 {cd,fa,n}/权重调整记录/固定 label_note；实测 details_json 343 字符无正文 |
| §4 消息仅本地判定、不发 LLM | ✅ | evaluation.py:122-127,33-35 仅内存判定返回 ts；唯一 LLM 出口 dialogue.py:79-94 不读评测表 |
| §4 探针边界（notif 元数据、audio 仅能量） | ✅ | NotificationProbe.kt:39-48（标题仅本地 HMAC 输入）、AudioProbe.kt:72-76（仅 dB 整数）、UsageProbe.kt:94、ScreenProbe.kt:30-38 |
| §2.5-7 加密 SharedPreferences | ✅ | SettingsStore.kt:11-17 EncryptedSharedPreferences AES256_GCM/SIV，probe_* 同库 :61-73 |
| §7.1 配置取值钳制、仅接受已注册探针 | ✅ | SettingsStore.kt:59,69（floor 5–50、interval 5s–6h）；ProbeManager.kt:96,104 |
| §2.3/§6 架构映射、8 个 sensor capability、manifest 注册表生成+fallback | ✅ | 6 探针→8 能力逐一吻合；MqttPort.kt:162,189-192 fallback 亦 8 项 |
| §2.5-6 音频联动与"已关闭"优先于"不可用" | ✅ | ProbeManager.kt:29,43-44；Screens.kt:788/790；截图 17 证实 |
| §6 低电量 usage/motion 暂停、env/screen 继续 | ✅ | batterySensitive=usage/motion/audio；截图 14 证实 |
| §3.8 接口与发现页卡片字段、代理标签披露 | ✅ | api.py:152-163；runtime.py:268；Screens.kt:508-539；截图 12 证实（含"不是人工标注"披露） |
| §4 审计覆盖（闸值/处境/评测运行） | ✅ | evaluation.py:231,234,272 → audit.py:30-36；audit_log 无内容字段 |
| §6 五张截图路径与内容 | ✅ | 12/13/14/15/17 均存在且与声明一致 |
| §9 九个同步位置存在且编号正确（含 §13） | ✅ | technical-design.md:554,647,661,681,724,983,1006,242,26（清单完整性问题见 MED-9） |

---

## 3. §1.2 五个优先审计点结论

### 点 1：代理标签是否可接受 —— **不可接受作为自动调闸输入；仅可作只读指标**

偏差全部同向压低 Precision，且部分方向文档未承认：

- **FA 混同三种状态**："未投递 / 未看见 / 看见但拒绝"。代码把 `expired` **和 `failed`** 都计 FA（evaluation.py:143-144），无投递/交互证据要求；文档 §3.3 只写"过期无反馈"（LOW-9）。intent TTL 仅 10 分钟（policy.py:16），OPENED 需用户手动点按（IntentExecutor.kt:111-116）；设备离线时 intent 不投递（outbox.py:53-55）仍会过期→FA。锁屏/离开超过 10 分钟即 FA。
- **关键词误判方向未披露**：需求词表含"？/查/找/写/做/烦"等（evaluation.py:15-19），闲聊问句也计需求 → MN 虚高、Recall 被压低。文档只承认漏判。
- **MN 归因依赖系统节律**：采样 300s（config.py:61）使 15 分钟窗内约 3 次静默决策；闸值越高静默越密、MN 越易命中（evaluation.py:179-181）。
- **NR 灌水**：静默白名单 + 5 分钟节律使 NR 每日约 288 条，accuracy 与 false_alarm_rate 在线上严重失真（MED-12）；冒烟数据的 38% 误报率不代表生产口径。

**稳态推演（模型分析）**：w=0.6、gate 0.30、每日 3 提案、50% 可达、看见者 60% 接受 → 14 天 CD≈13/FA≈29，P≈0.31<0.5 → 每次评测 +0.05；评测对同一 14 天窗重复计算、无样本消费台账 → gate 约 4 天爬至 0.85；提案归零后 cd+fa<8 冻结（evaluation.py:188），**无回退路径**。下调要求 P≥0.75（:192），而 P_obs≈可达率×接受率，即使 100% 接受也仅 0.5 —— 结构性不可达。**单调上爬→样本饥饿冻结是稳定吸引子，不是假设。**

缓解方向：FA 须有投递+交互证据（sent ack / TTL 内 screen-on），否则单列 unseen 不计 FA；TTL 与 presence 对齐；需求谓词语义化（§7.2#5 决断）。

### 点 2：双重调整 —— **比文档承认的更严重：时间维重复计罚**

- `policies.weight` 全部写入者：learning.py:35 EMA（α=0.1，clamp[0.05,1.0]）、:47 三连忽略 ×0.5、:52 投诉 ×0.5+24h 静默；evaluation.py:262 ×0.9（下限 0.05）、:265 +0.02（上限 1.0）。`situations.weight` 为另一字段，不进 score，不构成第三重。
- 同一条 Feedback 一次处理双调成立：ingest.py:245-247 consume → after_feedback → runtime.py:80-85 maybe_run；刚入库反馈已在评测窗内（evaluation.py:134 取最新 reaction）。
- **核心新发现**：`_adjust_situations`（evaluation.py:247-283）每次运行对**整个 14 天窗**重算处境 Precision 并再乘 ×0.9 / +0.02，**无已消费样本台账**。防抖 10 分钟 → 同一批历史样本每天最多被重罚 144 次。这超出文档承认的"两个更新器叠加"。
- clamp 双方一致 [0.05,1.0]，不会互推越界；审计已兑现（:272）。但不对称：降权乘性且快，升权需 P≥0.8 且 CD≥5，在 FA 偏差下几乎不可达。
- 最坏轨迹：w=0.6，两条间隔>10 分钟的 COMPLAINED → 0.6→EMA 0.44→×0.5=0.22→评测×0.9=0.198；第二条触底 0.05，各附 24h 静默；恢复依赖新提案正反馈，而提案又被高闸值阻断 → 死锁。

缓解方向：评测只消费增量样本（记录已消费决策 ts/id）；处境调整限每日一次；合并为单一更新器（§7.2#4 仅建议未实现）。

### 点 3：在线评测反馈回路自我强化 —— **不可接受**

- **无探索/holdout/对照**：探索仅存在于 channel/tone 选择（policy.py:29-33，explore_rate 0.1）；概率闸（policy.py:209）只对过闸提案随机稀释，从不放行闸下提案；discovery 的 holdout（discovery.py:12-15,78-79）只服务信号候选。§7.1 声称的"透明窗"缓解实为 UI 只读文案（technical-design.md:501；截图 12"只读透明窗，不是确认门"）——**机制层未兑现，文档与代码不符**。
- **版本混合**：`policy_decisions` 无 gate/policy_version 列（002_evaluation.sql:4-16），只有 score；14 天窗指标无法按闸值版本分段解释（§7.2#3 承认未实现）。
- **指标变好体验变差的路径**：gate↑ → 仅最高分提案存活 → Precision 靠分母收缩（选择效应）上升、Recall 崩；Recall 下调又被 P≥0.75 锁死 → 单向棘轮；gate↑ 使 below_gate 静默更密 → MN 归因更易 → Recall 进一步恶化，正反馈。
- **冻结不可见**：`gate_reason` 初始化为 `insufficient_samples`（evaluation.py:187），仅在两个调整分支覆写（:191,194）；P∈[0.5,0.75) 的稳定带被误标为样本不足（MED-4）。实测：8 个提案样本、P=0.625 的快照即记 `insufficient_samples`。运维无法区分"健康稳定"与"样本饥饿冻结"。

缓解方向：decisions 增记当时 gate/weight 快照；小概率闸下放行（标记 explore）或设对照处境；样本不足时 gate 向 0.30 自动衰减；修正 reason 命名（stable/dead_band）。

**总体判断**：该回路作为"护栏"不称职——传感器系统性偏置、无对照组、无逃逸路径的单向执行器。上下限与审计只防数值越界，不防行为收敛到消音。建议降级为只读观测（符合 E1 披露），在落地增量消费、投递感知 FA、探索/衰减、版本留痕之前禁用自动调闸与处境调权。

### 点 4：远端配置权限 —— **已披露的开发期取舍成立；生产阻断 + 3 个未披露放大器**

- 已披露：mosquitto.conf:3-4（1883、allow_anonymous true、仅 127.0.0.1）；MqttPort.kt:68-87 无 TLS、无凭据（credential 存而不用）、:136 CONFIG 无来源/签名校验。宿主任意进程及模拟器内任意 App（经 10.0.2.2）可下发配置。mind/app 无 ConfigUpdate 下发入口，攻击面即 broker 本身。
- 未披露放大器：**MED-5** 远端可**开启**麦克风（ProbeManager.kt:94-100 接受 `probe.audio.enabled=true`，若 RECORD_AUDIO 曾授予即启动，无新用户同意；§7.1 只披露"可关闭"）；**MED-6** 配置变更仅 logcat（ProbeManager.kt:113），无上行回执，设计 §8.6"配置变更必记"落空；**HIGH-3** dev/evaluation 成为配置之外的第二个调闸放大器。
- 设备侧取值钳制属实（interval 5s–6h、floor 5–50、仅已注册 id），恶意数值无法突破；但 enabled 把任意无法识别字符串当 false（ProbeManager.kt:97，fail-closed，LOW 级语义问题）。

### 点 5：回滚完整性 —— **部分不可执行**

- **C1 代码回滚：不可执行（HIGH-5）**。§2.7 称"恢复 sensors/ 下原采集器与逐个启动逻辑"，但全工作区无 git、无 *.bak/old/legacy 源码备份；6 个原采集器源码已不存在，"恢复"无来源，只能重写。MqttPort 硬编码 fallback 确在（MqttPort.kt:162,189-192），但只保 manifest 上报，不恢复采集。
- **C2 运行期回滚：部分可执行（MED-8）**。eval_gate 存 kv（evaluation.py:66-77），**无 API/环境变量入口**，只能直改数据库；且无评测禁用开关，下一次 Feedback/每日任务会重新调闸（runtime.py:83,239），重置不持久。"禁用闸值比较""评测保留只读"均需改代码（`run(persist=False)` 未暴露）。
- **C2 完全代码回滚：可执行**（手工删 policy.decide 闸值段与 evaluation 调用，局部小改）。
- **数据回滚：可执行**。旧路径（learning/discovery）零引用新表；删两表不影响旧逻辑。注意现状 policy.decide 无条件写 policy_decisions（policy.py:176-183），须先回滚代码再删表。

---

## 4. 发现清单

### 4.1 HIGH（6 项，全部阻断）

| ID | 披露状态 | 问题 | 证据 | 修复方向 |
|---|---|---|---|---|
| HIGH-1 | 未披露 | **notif 隐私开关失效**：`probe.notif.enabled=false` / UI 关闭后 notif.meta 仍持续产生上报，状态页却显示"已关闭" | `emit()` 无 running/enabled 守卫（SensorProbe.kt:102-110）；`onNotification` 无守卫、`onStop()` 空（NotificationProbe.kt:31,34-49）；Listener 无条件转发且 onListenerConnected 绕过 isEnabled 直接 start（CompanionNotificationListener.kt:15,18-20）；start() 只查权限不查 isEnabled（SensorProbe.kt:61-74）。协调者已复核原文 | emit/onNotification 加 running+enabled 守卫；onListenerConnected 尊重 isEnabled |
| HIGH-2 | 未披露 | **注销 purge 漏两张新表 + eval kv 键**：evaluation_runs 无 TTL → 账户注销后永久残留；policy_decisions 仅靠全局 30 天维护间接老化、注销时不删；`eval_gate:<account>`/`eval_last_ms:<account>` 残留。违背设计 §4.8 全量物理删除，重新打开此前审计 H13；提案 §4 隐私表未披露 | memory.py:64-70 清单缺 policy_decisions/evaluation_runs/kv；evaluation.py:67,236 键名；协调者已复核原文 | purge 补表与 kv 键；evaluation_runs 设保留期（§7.2#1 决断） |
| HIGH-3 | 未披露 | **dev/evaluation 弱鉴权 + 无生产门控 + 绕过防抖**：持任一设备 token 可反复触发 run() → 处境权重压至 0.05、闸值推至 0.85 → 消音 DoS / 指标操纵 | api.py:161-163 用 `Depends(identity)`（对比 :275/:279 同类 dev 端点用 `require_user`）；直调 run() 绕过 maybe_run 防抖（evaluation.py:285-294）；main.py 无 dev/生产门控。协调者已复核原文 | require_user + 生产禁用 + 限频/复用防抖 |
| HIGH-4 | 既有·未披露 | **默认 dev_token 硬编码 + CORS ***：知默认值者获完整用户权限（含 HMAC 密钥导出、删账户）；现仅 127.0.0.1 绑定缓解，真机联调绑 0.0.0.0 即升 CRITICAL | config.py:59 默认 "dev-user-token"；api.py:52-57 CORS *；:287-290 hmac 导出。协调者已复核 config 原文 | 启动强制随机 token、删除默认值并轮换、收紧 CORS |
| HIGH-5 | 声称不实 | **C1 代码回滚不可执行**：无 git、无备份，原 6 采集器源码不存在，§2.7"恢复"无来源 | 工作区 find 无 *Collector* 源码/备份；sensors/ 仅 2 适配器 | 建立 git 或归档原源码；否则 §2.7 改写为"仅前向修复" |
| HIGH-6 | 部分披露 | **评测回路动力学不称职**：FA 系统性偏差 + 单向棘轮 + 样本饥饿冻结 + 无探索/对照 + 14 天窗重复计罚（§3 点 1–3） | evaluation.py:143-144,186-194,247-283；policy.py:16,209；discovery.py:12-15 | 降级只读，或落地增量消费台账、投递感知 FA、闸值衰减/闸下探索、policy_version 留痕、gate_reason 语义修正 |

### 4.2 MEDIUM（12 项；5–8 阻断）

| ID | 阻断 | 问题 | 证据 |
|---|---|---|---|
| MED-1 | 否 | audio 的 `interval_ms` 存而不用（硬编码 delay 5s）；MotionProbe 活动识别请求间隔硬编码 60s；日志却报 applied | AudioProbe.kt:78；MotionProbe.kt:105；ProbeManager.kt:102-110 |
| MED-2 | 否 | MQTT 重连 startAll() 会启动处于低电量暂停的探针（start() 不查电池态），短暂绕过低电量策略直至下一次电池广播；且 startAll 仅由 onConnected 触发，MQTT 不通探针永不启动 | SensorProbe.kt:61-74；CompanionService.kt:91-100 |
| MED-3 | 否 | 电池策略依赖 EnvProbe 存活：env 被禁用/停止即注销电池接收器，低电量暂停/恢复随之失效（远端配置可触发） | EnvProbe.kt:60-70,94-98 |
| MED-4 | 否 | `gate_reason` 稳定带误标 `insufficient_samples`（初始化后仅在调整分支覆写），运维无法区分健康稳定与饥饿冻结；实测 8 样本 P=0.625 即触发 | evaluation.py:187,191,194；mind.db 快照 |
| MED-5 | **是** | 远端可开启麦克风，无新用户同意（§7.1 只披露"可关闭"） | ProbeManager.kt:94-100；AudioProbe.kt:44-50 |
| MED-6 | **是** | 配置变更不入审计：设备仅 logcat、无上行回执，设计 §8.6 必记落空 | ProbeManager.kt:113 |
| MED-7 | **是** | 跨账户写风险：`UPDATE policies` 仅 WHERE situation_id；situation ID 取 ULID 尾 8 位（≈40bit），policies PK 无账户列 → 碰撞可改他人策略，触红线 1 边界 | evaluation.py:268-270；situation.py:125；001_init.sql:119-120。协调者已复核原文 |
| MED-8 | **是** | 运行期闸值回滚无入口、重置不持久；"评测只读"未暴露 | evaluation.py:66-77；api.py 无写 kv/gate 端点；runtime.py:83,239 |
| MED-9 | 否 | §9 同步清单不完整：漏 §4.1 模块表（learning 仍写"Feedback 唯一消费者"）、§2 架构图、§11 mind 目录树（设计 :979 要求三处同步） | technical-design.md:979；ingest.py:246-247→runtime.py:80-85 |
| MED-10 | 否 | §10 文件清单漏列实际含接线的 AppGraph.kt、MainViewModel.kt、core/Models.kt:55、core/ApiClient.kt:151 | 现状代码 |
| MED-11 | 否 | §3.6"评测窗口 14 天与信号发现 holdout 窗口一致"不实：holdout=7 天，14=训练+holdout 总窗 | discovery.py:11-12 |
| MED-12 | 否 | NR 灌水（每日约 288 条静默 tick）使 accuracy/false_alarm_rate 线上失真，UI 展示误导 | evaluation.py:167-183；config.py:61 |

### 4.3 LOW（9 项）

| ID | 问题 | 证据 |
|---|---|---|
| LOW-1 | 低电量边界为 `pct <= floor`，文档写"低于阈值"（措辞差） | ProbeManager.kt:70 |
| LOW-2 | applyConfig 日志/返回钳制前原始值；enabled 把任意无法识别字符串当 false | ProbeManager.kt:90,97,107 |
| LOW-3 | 卡片样本提示条件 `episodes<8`（四象限总数）与闸值门槛 `cd+fa≥8` 口径不同，静默多样本少时漏提示；8 硬编码重复 MIN_PROPOSED | Screens.kt:530 |
| LOW-4 | Screens.kt 850 行超项目 800 行上限 | ui/Screens.kt |
| LOW-5 | HIGH_SAMPLING_RATE_SENSORS 权限现探针无需（最高 50Hz），不在设计 §5.2 清单；无 VCS 无法对基线核验"未新增权限" | AndroidManifest.xml:15-16；MotionProbe.kt:84 |
| LOW-6 | sender_hmac 截断 8 hex=32bit，抗离线猜解/碰撞弱于设计 §8.4 意图；建议 ≥64bit | NotificationProbe.kt:65 |
| LOW-7 | 明文流量全构建放行（应仅 debug） | network_security_config.xml base-config；AndroidManifest.xml:28 |
| LOW-8 | 静默 reason 白名单与黑名单当前等价，但未来新增 reason 会被白名单默认排除（与黑名单语义相反） | evaluation.py:30；policy.py:191-220 |
| LOW-9 | `failed`（投递失败）也计 FA，文档 §3.3 只写"过期无反馈" | evaluation.py:143 |

### 4.4 观察（1 项）

| ID | 内容 |
|---|---|
| OBS-1 | **验证记录 provenance 疑点**：audit_log 有 3 条 `eval.run`，evaluation_runs 仅 2 行。取证比对：缺失快照 id=`01M90E04CKZS7ETHEWEYSQ2K64`（ts=1796384756123）。现行代码快照 INSERT 先于 eval.run 且各自独立提交（evaluation.py:218-234；db.py:51-58），防抖跳过与 persist=False 均不写审计，seed 工具两表都不写，代码无 evaluation_runs DELETE → 该状态只能来自验证期间 DB 重置/恢复或旧版本代码。非现行代码缺陷，但建议 §6 补注 provenance。 |

### 4.5 生产阻断项（已披露，上线前必须兑现）

- MQTT：TLS + 每设备 ACL + 配置授权（§1.2.4 / §7.1 已披露；mosquitto.conf:3-4）。
- 音频启用仅限本地 UI 同意（MED-5）。
- 配置变更上行回执入 audit_log（MED-6）。

---

## 5. §8 审计检查清单逐条结论

| # | 清单项 | 结论 | 依据 |
|---|---|---|---|
| 1 | 变更范围一致、无夹带 | **部分✓** | 无范围外功能（事件 8 种均在设计 §3.5 内；新端点仅 §3.8 声称者；UI 仅评测卡片+探针区）；但 §10 漏 4 文件（MED-10） |
| 2 | 设备不上报原始数据、不做端侧开口判断 | **✓** | §2 表探针边界行；IntentExecutor 只执行下行 intent |
| 3 | 只增不改、迁移向前兼容、回滚保留新表不影响旧逻辑 | **✓** | 002 仅 CREATE；db.py forward-only；旧路径零引用新表（须先回滚代码再删表） |
| 4 | 闸值上下限、样本门槛、审计与回滚路径 | **部分✓** | 上下限/门槛/审计✓；回滚✗（MED-8、HIGH-5） |
| 5 | 代理标签局限在 UI 与文档如实披露 | **部分✓** | UI 披露✓（截图 12）；文档漏 failed 计 FA（LOW-9）、关键词误判、冻结吸引子、重复计罚（HIGH-6） |
| 6 | 评测不读取/持久化不该保留的内容 | **✗** | HIGH-2 注销残留；details_json 本身干净✓ |
| 7 | 低电量策略不误停关键采集 | **部分✓** | 只暂停 batterySensitive✓；重连绕过（MED-2）、env 连带失效（MED-3）✗ |
| 8 | Manifest 与真实能力一致 | **✓** | 8 能力注册表生成 + fallback 一致 |
| 9 | technical-design.md 同步更新 | **需执行** | §9 九位置属实但清单需补三处（MED-9） |

---

## 6. 文档修订清单（合并回 technical-design.md 前）

**§9 九项之外补充**：§4.1 模块表（evaluation 为 Feedback 第二消费者）、§2 架构图、§11 mind 目录树。

**提案自身修订**：
1. §3.3：补"failed 计 FA"、关键词误判方向（闲聊问句计需求）、FA 混同未投递/未看见/拒绝三态。
2. §3.5：回路图 maybe_run 实际位于 ingest→runtime 回调链，而非 learning.consume 内。
3. §3.6：holdout 口径改 7 天（14=训练+holdout）；补分母为零返回 0.0 的约定。
4. §3.10 / §2.7：回滚声称按 HIGH-5 / MED-8 改写或补入口。
5. §4 隐私表：补 HIGH-2 注销残留缺口与修复承诺。
6. §6：补 gate_reason 误标说明（MED-4）与 OBS-1 provenance 注记。
7. §7.1：补 HIGH-1/3、MED-5/6/7、重复计罚与冻结吸引子；"透明窗"缓解改写为 UI 披露（机制层未兑现）。
8. §7.2：决断 #1（evaluation_runs 保留期）、#3（policy_version）、#4（单一更新器）——三者均为阻断项前置。
9. §10：补 AppGraph.kt、MainViewModel.kt、core/Models.kt、core/ApiClient.kt。

**代码侧随修（非阻断）**：MED-1/2/3/4/12、LOW-1…LOW-9；Screens.kt 拆分；移除无需的 HIGH_SAMPLING_RATE_SENSORS；sender_hmac ≥64bit；明文仅 debug。

---

## 7. §11 审批记录建议

| 角色 | 结论 | 日期 | 备注 |
|---|---|---|---|
| 设计审计 | **有条件通过** | 2026-12-04 | 声明与代码高度一致（§2）；完成 §6 文档修订后通过 |
| 安全/隐私审计 | **不通过** | 2026-12-04 | HIGH-1/2/3/4 修复 + §4.5 生产阻断兑现后复审 |
| 工程负责人 | **不通过** | 2026-12-04 | HIGH-5/6、MED-7/8 修复后复审；评测回路建议先降级只读 |

**复审门槛**：HIGH 6 项 + MED-5/6/7/8 全部关闭，或评测自动调闸/处境调权正式降级为只读（HIGH-6 的替代关闭路径）且 HIGH-5 回滚来源落实。

---

## 附录 A：独立验证命令与结果

```text
$ python -m pytest mind/tests/test_mind.py -v
14 passed in 2.53s   （系统 python3 缺 aiosqlite，须用项目 venv）

$ sqlite3 只读查询 data/mind.db
tables: 含 policy_decisions / evaluation_runs，旧表齐全
policy_decisions: 21 行（below_gate×8 / intent_created×10 / probability_gate×3）
evaluation_runs: 2 行（5,3,3,5 / 0.625×3 / gate 0.3→0.3）
audit_log: eval.run×3、intent.create×8、pairing.*×2、trait.onboarding×1
details_json: 343 字符，仅计数/ID/reason/label_note，无消息正文
eval.run target 01M90E04CKZS7ETHEWEYSQ2K64 无对应快照（OBS-1）
```

截图核对：`.screenshots/12-evaluation.png`（卡片字段+披露）、`13-probes.png`（权限+探针）、`14-probes-battery.png`（usage/motion 低电量暂停、env/screen/notif 运行）、`15-probe-config.png`（usage 远端关闭生效）、`17-probes-all.png`（audio 已关闭）。

## 附录 B：与此前审计（technical-design-audit.md）的联动

- **H13（遗忘）被重新打开**：HIGH-2。
- **H10/M6（ConfigUpdate 攻击面）** 随设备消费而激活：提案 §7.1 已披露；伪造 Feedback 毒化现可额外推动 eval_gate（新放大器，未披露，并入 HIGH-6）。
- 审计哈希链保持（evaluation 经 audit.log）；闸值/预算持久化符合 M1 修复方向。
- §3.6 holdout 口径错误为此前审计未覆盖的新发现（MED-11）。

## 附录 C：复审记录（2026-12-04）

复审对象：[design-change-proposal.md](./design-change-proposal.md) v1.4。方式：项目 venv 实跑 pytest（37 passed）、模拟器实跑、`data/mind.db` 只读查询、adb/logcat。

| 门槛项 | 结论 | 证据 |
|---|---|---|
| HIGH-1 行为闭环 | 关闭 | `tools/verify_notif_privacy.py` 输出 PASS：开关开→注入通知→`notif.meta` +1；开关关→注入→40s 内 +0；状态页显示“已关闭” |
| MED-5 远端麦克风 | 关闭 | 按协议下发 `probe.audio.enabled=true`；logcat `remote audio enable rejected`；状态页 audio 仍“已关闭”（`.screenshots/25-probe-remote-audio.png`） |
| MED-6 配置回执 | 关闭 | 复审中发现 `ingest.py` 的 `log` 命名冲突导致 `probe.config` 审计写入抛错；已修复并新增回归测试。实测 `sys.probe_config` 入库且 `audit_log` 出现 `probe.config/audio` |
| 低电量策略 | 关闭 | 5% 放电：usage.app、motion 显示“低电量暂停”，screen/env/notif 运行；`battery reset` 后恢复（`.screenshots/24-probe-low-battery.png`） |
| HIGH-2/3/4/5/6、MED-7/8 | 关闭 | 见提案 §12/§13 的 v1.3 修复与本轮复跑；`pytest` 37 passed |

**结论**：复审门槛全部满足，审计关闭。§4.5 的生产阻断项（MQTT TLS/ACL、正式认证、静态加密）与本次变更范围无关，仍须在上线前兑现。
