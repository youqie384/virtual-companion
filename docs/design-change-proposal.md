# 方案变更提案：AWARE 式探针架构与 ProactiveAgent 评测回路

| 项 | 内容 |
|---|---|
| 文档版本 | v1.3（P0 修复已落地，待复审） |
| 日期 | 2026-12-04 |
| 状态 | **代码修复已执行；待审计复审** |
| 变更范围 | Android 采集层（探针架构）、心智学习回路（主动开口评测） |
| 依据文档 | [technical-design.md](./technical-design.md) v2.1 |
| 审计报告 | [design-change-proposal-audit.md](./design-change-proposal-audit.md) v1.0 |
| 外部参照 | AWARE Client（Apache-2.0）、ProactiveAgent / ProactiveBench（ICLR 2025, Apache-2.0） |
| 影响等级 | 中高：Android 采集层重构；数据库新增表；策略开口行为改变 |
| 是否改变端口协议 | **向后兼容新增** `Intent.action / action_json`；`port.v1` 信封、主题、Ack、presence 语义不变，旧客户端忽略新字段 |
| 审计结论 | 不予批准：CRITICAL 0 / HIGH 6 / MEDIUM 12 / LOW 9 / 观察 1 |
| 复审门槛 | 6 项 HIGH + MED-5/6/7/8 全部关闭；HIGH-6 按方案 B 验收；HIGH-5 回滚来源落实 |

> 说明：v1.0 描述的是“已实现、待审计”的变更；v1.1 根据审计报告修订文档；v1.2 记录四项决策；v1.3 已按决策执行 P0 修复并同步主设计文档；**v1.4 补齐三项行为证据并关闭审计（附录 C）**。
>
> 审计基线：本提案的代码实现已在工作区，但审计未通过。任何“已实现”表述仅指功能存在，不代表已通过安全、隐私、动力学或可回滚性审计。

### 0.1 版本记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-12-04 | 初版：记录 AWARE 探针架构与 ProactiveAgent 评测回路 |
| v1.1 | 2026-12-04 | 审计响应：披露 HIGH/MED/LOW，纠正事实错误，重写回滚与风险，补充修复计划；未改代码 |
| v1.2 | 2026-12-04 | 记录 D1–D4 决策（方案 B、git/归档、180 天、下线 dev 端点）及实施后果；未改代码 |
| v1.3 | 2026-12-04 | 执行 P0 修复：git 基线、下线 dev 端点、HIGH-1/2/3/4/6、MED-5/6/7/8、MED-1/2/3/4/12、LOW-2/5；同步 technical-design.md §9 的 12 处位置 |

### 0.2 已定决策（2026-12-04）

| 编号 | 决策 | 影响 |
|---|---|---|
| D1 | HIGH-6 采用**方案 B**：不降级为只读，完整修复评测回路 | 必须实现增量消费、投递感知 FA、闸值衰减/探索、`policy_version` 留痕 |
| D2 | 允许为 HIGH-5 **初始化 git / 归档原采集器** | 先建立可回退来源，再谈 C1 回滚 |
| D3 | `evaluation_runs` **保留期 180 天** | 与 `policy_decisions` 30 天不同，需独立清理策略 |
| D4 | **直接下线所有 `dev` 端点** | 删除 `/api/v1/dev/*`；App 的“让她说一句”需移除或改为 debug-only 之外的能力 |

> D1 意味着 §11 中“降级只读”的替代关闭路径不再适用；HIGH-6 必须按方案 B 验收。



---

## 1. 变更摘要

本次包含两项变更，互相独立：

| 编号 | 变更 | 目的 | 主要影响 |
|---|---|---|---|
| C1 | 吸收 AWARE 的 probe 架构 | 把零散采集器收敛为可注册、可配置、可观测、电量友好的探针体系 | Android `probe/` 层、能力清单、状态页、远端配置 |
| C2 | 纳入 ProactiveAgent 的评测方法 | 让“该不该开口”具备可审计的质量度量，并反馈到策略闸值 | 心智 `evaluation` 模块、`policy` 决策、数据库、API、发现页 |

### 1.1 明确不改变的部分

- 不做功能裁剪式 MVP 的原则不变。
- “感知分布式 / 决策集中式 / 表达本地化”不变。
- 端口协议 `port.v1` 不变；设备仍只上报事件、不上报原始数据。
- 端侧仍不做“该不该开口”的判断；探针只负责采集与事件化。
- 数据出机边界不变；本次没有新增任何 LLM egress。
- 原有 `events / states / situations / policies / intents / feedback` 等表结构不变，只新增两张评测表。

### 1.2 五个优先审计点的审计结论

| 审计点 | 审计结论 | 文档处置 |
|---|---|---|
| 代理标签是否可接受 | **不可接受作为自动调闸输入；仅可作只读指标**。FA 混同“未投递/未看见/拒绝”，关键词误判方向未披露，NR 灌水 | 见 §3.3、§3.11；高风险项 HIGH-6 |
| 双重调整 | **比原文承认的更严重**：评测每次对 14 天窗重算并重复乘 0.9 / +0.02，同一批历史样本可被反复计罚 | 见 §3.10、§7.1；HIGH-6 |
| 在线评测反馈回路 | **不可接受**：无探索/对照/回退，FA 偏差 → 闸值单向棘轮 → 样本饥饿冻结 | 见 §3.11、§12；HIGH-6 |
| 远端配置权限 | 开发期取舍成立，生产阻断明确；另有麦克风远程开启、配置变更不入审计两个未披露放大器 | 见 §2.8、§7.1；MED-5/6 |
| 回滚完整性 | C1 代码回滚**不可执行**（无 git/备份/原源码）；C2 运行期回滚无入口且重置不持久 | 见 §2.7、§3.10；HIGH-5、MED-8 |

### 1.3 审计阻断项

以下问题在修复或降级前不得进入生产。**v1.3 的修复状态见 §12 与 §13；本表保留审计时的原始记录。**

| 编号 | 阻断问题 | 性质 |
|---|---|---|
| HIGH-1 | notif 探针关闭后仍持续上报 | 隐私开关失效 |
| HIGH-2 | 注销 purge 漏 `policy_decisions / evaluation_runs / eval_* kv`，`evaluation_runs` 无 TTL | 遗忘承诺失效 |
| HIGH-3 | `POST /api/v1/dev/evaluation` 持设备 token 即可绕过防抖反复调闸 | 鉴权与 DoS |
| HIGH-4 | 默认 `dev-user-token` + CORS `*` + HMAC 导出 | 既有鉴权缺陷 |
| HIGH-5 | C1 回滚无来源（无 git/备份，原采集器源码不存在） | 可回滚性不实 |
| HIGH-6 | 评测回路单向棘轮、样本饥饿冻结、重复计罚 | 动力学不称职 |
| MED-5 | 远端可开启麦克风，无新用户同意 | 隐私 |
| MED-6 | 探针配置变更不入审计 | 合规 |
| MED-7 | `UPDATE policies` 未带账户条件，存在跨账户写风险 | 多租户边界 |
| MED-8 | 闸值回滚无入口、重置不持久 | 可运维性 |



---

## 2. 变更 C1：吸收 AWARE 探针架构

### 2.1 变更前问题

原 Android 实现中，6 个采集器（Usage / Screen / Env / Motion / Audio / Notification）各自管理生命周期：

1. 没有统一契约：每个类的启动、停止、权限判断、错误处理方式不同。
2. 能力清单在 `MqttPort` 中硬编码，与真实采集能力可能脱节。
3. 没有统一的探针状态，UI 只能看到“服务是否启动”，看不到单项采集是否工作。
4. 没有配置入口；服务端 `ConfigUpdate` 虽在协议中定义，但设备端忽略。
5. 没有电量策略；设计文档 §5.2 已明确电池优化限制，但采集层未做降级。

这与技术设计 §5.1 的模块化目标、§3.4 的 `ConfigUpdate`、§5.2 的功耗约束不一致。

### 2.2 吸收的核心内容

只吸收**契约与管理层**，不复制 AWARE 的代码：

| AWARE 概念 | 本次实现 |
|---|---|
| 自描述传感器 | `SensorProbe`：`id / description / capabilities / batterySensitive / requiredPermissions` |
| 传感器注册表 | `ProbeManager`：注册、启停、能力清单、状态、配置 |
| 传感器配置 | `probe.<id>.enabled`、`probe.<id>.interval_ms`、`battery_floor_pct` |
| 低电量策略 | 低于阈值且未充电时暂停 `batterySensitive` 探针，恢复后自动重启 |
| 能力上报 | Manifest 的 sensor 列表由注册表生成 |
| 传感器状态 | `ProbeStatus` 暴露运行/暂停/不可用/最近事件，状态页展示 |

### 2.3 架构

```
CompanionService
  ├── EventPipeline（事件化 + Room 落盘）
  ├── ProbeManager（注册表 / 生命周期 / 配置 / 电量 / 状态）
  │     ├── UsageProbe        → usage.app
  │     ├── ScreenProbe       → sys.screen
  │     ├── EnvProbe          → power.battery, env.light
  │     ├── MotionProbe       → motion.activity, motion.step
  │     ├── NotificationProbe → notif.meta
  │     └── AudioProbe        → audio.energy（可选）
  ├── MqttPort（manifest / heartbeat / intent / ack / config）
  └── IntentExecutor
```

事件驱动入口：

```
NotificationListenerService ─┐
ActivityReceiver ────────────┼──► 对应 Probe 实例 ──► EventPipeline
系统广播（屏幕/电池）────────┘
```

### 2.4 关键决策

| ADR | 决策 | 理由 | 代价 / 未采纳项 |
|---|---|---|---|
| P1 | 探针自描述，管理器只做编排 | 与 AWARE 一致；新增探针不改管理器 | 探针需要遵守契约 |
| P2 | 采样循环仍由探针内部持有，不引入单 ticker | 现有循环已验证；避免一次性重写采样逻辑引入回归 | 不是 AWARE 的集中调度；时间片不可全局统一 |
| P3 | 只有 `batterySensitive` 探针参与低电量暂停 | 屏幕/环境/通知成本低，停掉会损害核心情境 | 功耗收益有限，需真机验证 |
| P4 | Manifest 从注册表生成，保留硬编码 fallback | 能力清单与实现一致；服务未启动时仍可上报 | fallback 需随新探针同步维护 |
| P5 | 远程配置只支持 enabled / interval / battery_floor | 覆盖当前产品需要；避免照搬 AWARE 全量配置 | 不是完整 AWARE 配置协议 |

### 2.5 行为变化

1. `CompanionService` 不再逐个启动采集器，而是 `ProbeManager.startAll()`。
2. `CompanionNotificationListener` 只把通知交给 `NotificationProbe`，不再直接写 pipeline；监听连接成功时会尝试重新启动探针。
3. `ActivityReceiver` 只把活动识别结果交给 `MotionProbe`。
4. `MqttPort` 的 sensor 列表来自 `ProbeManager.manifestSensors()`；actuator 列表仍由端口维护。
5. `ConfigUpdate` 会被处理：
   - `probe.<id>.enabled`
   - `probe.<id>.interval_ms`
   - `battery_floor_pct`
   - 注意：配置变更当前只写 logcat，未上行回执、未入 `audit_log`（MED-6，未修复）。
6. 音频探针的开关与 `SettingsStore.audioEnabled` 联动，状态页显示“已关闭”而不是“不可用”。注意：远端 `probe.audio.enabled=true` 可在用户未重新同意的情况下开启麦克风（MED-5，未修复）。
7. 探针配置持久化在加密 SharedPreferences（`probe_enabled_*`、`probe_interval_*`）。
8. 已知不一致：`audio` 的 `interval_ms` 存而不用（硬编码 5s）；`motion` 的活动识别请求间隔硬编码 60s，不读取配置（MED-1，未修复）。

### 2.6 与主设计文档的差异

| 设计文档 | 现状 | 说明 |
|---|---|---|
| §5.1 目录树 `sensors/` | 新增 `probe/`，`sensors/` 仅保留系统绑定适配器 | 需同步目录树 |
| §3.4 `ConfigUpdate` 未说明设备消费方式 | 设备已消费 enabled / interval / battery_floor | 需补协议使用说明 |
| §5.2 电池优化只做说明 | 增加探针级低电量暂停 | 新增行为，需审计 |
| §5.3 端侧职责 | 不变：仍只做事件化、缓冲、批量 | 无变化 |

### 2.7 回滚方案（按审计结论修订）

- 协议无变化，无需双端回滚。
- **代码回滚：当前不可执行（HIGH-5）**。工作区没有 git 历史，也没有 `*.bak / *old / legacy` 备份，原 6 个采集器源码已被删除；“恢复 `sensors/`”没有来源，只能重写。
- `MqttPort` 的硬编码 `defaultSensors()` 仍存在，但它只保证 Manifest 可上报，**不恢复采集逻辑**。
- 现行结论：在建立版本控制或归档原实现之前，C1 只能**前向修复**，不能声称可回滚。
- 数据无迁移：探针配置丢失不影响事件数据。
- 回滚后需重启前台服务。

### 2.8 审计发现（未修复）

| 编号 | 问题 | 当前状态 |
|---|---|---|
| HIGH-1 | `probe.notif.enabled=false` 后 `notif.meta` 仍持续上报；状态页却显示“已关闭” | 未修复。`SensorProbe.emit()` 无 running/enabled 守卫；`NotificationProbe.onNotification()` 无守卫；监听器无条件转发 |
| MED-1 | audio/motion 的 `interval_ms` 存而不用 | 未修复 |
| MED-2 | MQTT 重连 `startAll()` 会启动低电量暂停中的探针，且探针只在 MQTT 连接后启动 | 未修复 |
| MED-3 | 低电量策略依赖 EnvProbe 存活，env 被禁用后失效 | 未修复 |
| MED-5 | 远端可开启麦克风 | 未修复；仅文档披露 |
| MED-6 | 配置变更不入审计 | 未修复 |
| MED-7 | `UPDATE policies` 未带账户条件，存在跨账户写风险 | 未修复（既有 schema 问题被本次评测放大） |
| LOW-1 | 低电量边界 `pct <= floor` 与文档“低于阈值”措辞不一致 | 文档已按实际行为修正 |
| LOW-2 | 配置日志记录钳制前原值；`enabled` 解析把未知字符串当 false | 未修复 |
| LOW-5 | 声明了当前探针不需要的 `HIGH_SAMPLING_RATE_SENSORS` 权限 | 未修复 |

---

## 3. 变更 C2：ProactiveAgent 评测纳入学习回路

### 3.1 变更前问题

原学习回路只消费 Feedback，直接更新策略/处境/信号权重，缺少“主动开口质量”的整体评估：

1. 无法区分 **该说没说（MN）** 与 **不该说却说了（FA）**。
2. 没有 Precision / Recall / F1 这类可审计指标。
3. 静默决策没有留痕，无法复盘“为什么没开口”。
4. 权重调整只能靠单条反馈，缺少一个全局护栏。

### 3.2 评测口径映射

对齐 ProactiveAgent / ProactiveBench 的**指标定义**，不复制其代码；本实现是面向在线产品数据的重写。

| ProactiveAgent | 本实现 | 定义 |
|---|---|---|
| CD | Correct Detection | 主动提案 + 用户接受（OPENED / REPLIED） |
| FA | False Alarm | 主动提案 + 用户拒绝/忽略/过期无反馈 |
| MN | Missed Need | 静默 + 随后 15 分钟内用户主动提出需求 |
| NR | Non-Response | 静默 + 无需求 |
| Precision | 同 | `CD / (CD + FA)` |
| Recall | 同 | `CD / (CD + MN)` |
| F1 | 同 | `2PR / (P + R)` |
| Accuracy | 同 | `(CD + NR) / 全部` |
| False-Alarm | 同 | `FA / (FA + NR)` |

分母为 0 时实现返回 `0.0`（v1.0 文档未写明）。**审计结论：在 HIGH-6 关闭前，这些指标只能作为只读观测，不得作为自动调闸/调权的依据。**

### 3.3 代理标签（关键审计点）

ProactiveAgent 使用人工标注测试集与 Reward Model；本系统在线运行，没有人工标注，因此使用**可审计的代理标签**：

| 标签来源 | 规则 | 局限 |
|---|---|---|
| 用户需求（MN 的正类） | 用户消息包含“帮 / 怎么 / 计划 / 提醒 / 累 / ？ ”等关键词，且长度 ≥ 3 | 关键词召回有限；问候语会被排除，但语义需求可能漏判 |
| 提案被接受 | 最新 Feedback 为 OPENED 或 REPLIED | 用户可能只是误触 |
| 提案被拒绝 | 最新 Feedback 为 IGNORED / DISMISSED / COMPLAINED；`expired` 与 `failed` 都按 FA 计 | 把“未投递 / 未看见 / 看见但拒绝”混为一类；TTL 仅 10 分钟，锁屏或离线也会变成 FA |
| MN 归因 | 一个需求只归因给此前 15 分钟内最近的一次静默决策 | 300s 采样使窗口内约 3 次静默，闸值越高 MN 越易命中；也可能低估 MN |

**审计补充的标签偏差**（v1.0 未披露）：

1. **FA 三态混同**：设备离线时 intent 不投递（outbox），仍会过期计 FA；用户锁屏超过 10 分钟也会计 FA。
2. **关键词误判是双向的**：闲聊问句含“？/查/找/写/做/烦”也会被计为需求 → MN 虚高、Recall 被压低。原文只承认漏判。
3. **NR 灌水**：每账户每 5 分钟一条静默决策，每日约 288 条 NR，`accuracy` 与 `false_alarm_rate` 在线上严重失真；冒烟数据的 38% 误报率不代表生产口径。
4. **重复计罚**：评测每次对整个 14 天窗重算，同一批历史样本可被反复调整（见 §3.10、§7.1）。
5. **审计判定**：上述偏差同向压低 Precision，并形成“闸值单向上升 → 样本饥饿 → 冻结”的稳定吸引子。审计建议先只读；**决策 D1 选择方案 B 完整修复，不采用只读降级**，详见 §12。

**刻意排除**的静默原因：`budget_cap`、`silence_until`、`recent_intent`、`no_policy`。这些是系统主动克制或状态缺失，不应被当作“该说没说”。

### 3.4 数据模型新增

[002_evaluation.sql](../virtual-companion/mind/migrations/002_evaluation.sql)：

| 表 | 关键字段 | 用途 |
|---|---|---|
| `policy_decisions` | `account_id, ts_ms, situation_id, state_id, device_id, proposed, reason, score, availability, intent_id` | 记录每次开口评估，包括静默 |
| `evaluation_runs` | `cd, fa, mn, nr, precision, recall, f1, accuracy, false_alarm_rate, gate_before, gate_after, details_json` | 评测快照，可回看历史与闸值变化 |

索引：`(account_id, ts_ms)`、`(account_id, proposed, ts_ms)`。
保留期：`policy_decisions` 30 天，随维护任务清理；`evaluation_runs` **180 天（D3 已决，待实现）**。

### 3.5 学习回路

```
policy.decide
  ├── 读取 eval_gate
  ├── silence / gate / probability 判断
  ├── create_intent
  └── 写 policy_decisions（proposed 或 silent + reason）

Feedback
  └── ingest._handle_feedback
        ├── learning.consume（原有）
        └── runtime._after_feedback
              └── evaluation.maybe_run（10 分钟防抖）
                    ├── 计算 CD/FA/MN/NR 与指标
                    ├── 写 evaluation_runs
                    ├── 调整全局开口闸值
                    ├── 调整表现的处境权重
                    └── audit_log

每日任务
  └── discovery 完成后也会运行一次 evaluation
```

### 3.6 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| 评测窗口 | 14 天 | 信号发现训练 7 天 + holdout 7 天；14 天不是 holdout 窗口 |
| 需求归因窗口 | 15 分钟 | 静默决策 → 用户需求 |
| 最小提案样本 | 8 | 小于该值不调闸值 |
| 闸值默认 | 0.30 | `score = policy.weight × 可用性系数` |
| 闸值范围 | 0.15 – 0.85 | 防止完全消音或完全放开 |
| 闸值步长 | 0.05 / 0.10 | Precision < 0.3 时用 0.10 |
| Precision 上调阈值 | < 0.5 | 误报多 → 更谨慎 |
| Recall 下调阈值 | < 0.5 且 Precision ≥ 0.75，且 CD + MN ≥ 5 | 漏报多 → 更主动 |
| 处境降权 | 5 个样本、Precision < 0.4 → weight × 0.9 | 局部纠偏 |
| 处境加权 | 5 个样本、Precision ≥ 0.8 且 CD ≥ 5 → +0.02 | 局部强化 |
| 防抖 | 10 分钟 | Feedback 密集时不反复评测 |

### 3.7 关键决策

| ADR | 决策 | 理由 | 代价 |
|---|---|---|---|
| E1 | 用代理标签替代人工标注 | 在线运行、无标注预算 | 指标有效性受限，需要后续语义评审 |
| E2 | 预算/静默/角色间隔不计入 MN/NR | 避免惩罚刻意克制，保持指标语义 | 评测会少算一部分"未开口" |
| E3 | 评测结果同时调闸值与处境权重 | 全局与局部两级护栏 | 与 bandit 权重更新存在叠加，需审计 |
| E4 | 评测在线运行而非离线基准 | 能直接影响产品行为，形成闭环 | 存在反馈回路与分布漂移风险 |

### 3.8 可观测与接口

- `GET /api/v1/evaluation`：最新评测 + 历史 + 当前闸值。
- `POST /api/v1/dev/evaluation`：开发期立即评测。**按 D4，所有 `/api/v1/dev/*` 将下线**；下线后评测只能由 Feedback 或每日任务触发，App 状态页“让她说一句”需移除或改为非 dev 能力。
- `GET /api/v1/status` 附带 `evaluation` 摘要。
- Android 发现页新增“主动开口评测”卡片：Precision / Recall / F1、CD/FA/MN/NR、闸值、误报率、样本量说明。

### 3.9 与主设计文档的差异

| 设计文档 | 现状 | 说明 |
|---|---|---|
| §4.1 模块表 | learning 仍写“Feedback 唯一消费者” | 需改为 Feedback 第一消费者，evaluation 为第二消费者 |
| §4.5 表达策略 | 增加全局 `eval_gate` 闸值 | 需补充字段与规则 |
| §4.10 三个回路 | 新增“评测回路”作为学习回路的护栏 | 需更新回路表 |
| §6 数据模型 | 新增 `policy_decisions`、`evaluation_runs` | 需同步表清单；`policy_decisions` 缺 `policy_version/gate` 快照（HIGH-6） |
| §13 指标 | 接话率/打扰率之外增加 CD/FA/MN/NR、Precision/Recall/F1 | 需同步指标定义，并注明不可作自动调闸依据 |
| §12 施工顺序 | 评测回路属于阶段 6 的增强 | 需标注 |
| §2 架构图 / §11 目录树 | 未出现 evaluation | 需同步（设计 §11 要求模块表/架构图/目录树一致） |

### 3.10 回滚方案（按审计结论修订）

- **运行期回滚：部分可执行（MED-8）**。`eval_gate` 只存在 `kv` 中，没有 API 或环境变量入口；直接改数据库后，下一次 Feedback 或每日任务会重新调闸；没有“评测只读”开关；重置不持久。
- **完全代码回滚：可执行，但需手工改代码**。删除 `policy.decide` 的闸值判断与 `evaluation` 调用属于局部小改，不是运行时开关。
- **数据回滚：可执行**。先回滚代码，再删除 `policy_decisions / evaluation_runs`；旧路径（learning/discovery）零引用新表，删除不影响旧逻辑。
- **结论**：v1.0 中“将 `eval_gate` 设回 0.30 或禁用闸值比较”的表述不准确，不能作为运行期回滚方案。

### 3.11 审计发现（未修复）

| 编号 | 问题 | 当前状态 |
|---|---|---|
| HIGH-3 | `POST /api/v1/dev/evaluation` 用 `Depends(identity)`，设备 token 即可绕过防抖反复调闸 | 未修复 |
| HIGH-6 | 评测动力学：FA 偏差 → 闸值单向棘轮 → 样本饥饿冻结；无探索/对照/回退；14 天窗重复计罚 | 未修复；**D1 已选方案 B 完整修复** |
| MED-4 | `gate_reason` 在稳定带被误标为 `insufficient_samples` | 未修复 |
| MED-7 | `_adjust_situations` 的 `UPDATE policies` 未带 `account_id`，存在跨账户写风险 | 未修复 |
| MED-8 | 闸值回滚无入口、重置不持久 | 未修复 |
| MED-11 | “评测窗口与 holdout 一致”不实：holdout 为 7 天，14 天是训练+holdout | 本文已修正 |
| MED-12 | NR 灌水使 accuracy/false_alarm_rate 线上失真 | 未修复；UI 需加说明 |
| LOW-8 | 静默 reason 白名单与黑名单当前等价，未来新增 reason 默认被排除 | 未修复 |
| LOW-9 | `failed`（投递失败）也计 FA，v1.0 只写“过期无反馈” | 本文已修正 |
| OBS-1 | `audit_log` 的 `eval.run` 与 `evaluation_runs` 行数不一致，缺一条快照 | 非现行代码缺陷；本文 §6 补 provenance 注记 |

---

## 4. 安全与隐私影响

| 项 | 结论 |
|---|---|
| 新增出机数据 | 无。`policy_decisions` 只存分数/原因/ID，不存对话正文 |
| 需求判定读取用户消息 | 在心智服务本地读取 `messages.content`，不写入评测表、不发送给 LLM |
| 探针数据 | 仍为结构化事件；不上传原始通知正文、不上传音频 |
| 权限 | 未新增系统权限；音频仍为可选。但远端 `probe.audio.enabled=true` 可在无新同意时开启麦克风（MED-5，未修复） |
| 审计 | 闸值调整、处境权重调整、评测运行均写 `audit_log`；探针配置变更未入审计（MED-6，未修复） |
| 注销/遗忘 | **HIGH-2（阻断）**：purge 清单漏 `policy_decisions / evaluation_runs` 与 `eval_gate:* / eval_last_ms:*`；`evaluation_runs` 无 TTL，注销后永久残留。未修复 |
| 保留期 | 决策 30 天；评测快照未设上限（HIGH-2 未修复） |

---

## 5. 兼容性与迁移

| 对象 | 影响 |
|---|---|
| 端口协议 | 不变；旧设备/新心智可互通 |
| 数据库 | 仅新增表；迁移 forward-only，不修改旧表 |
| 旧数据 | 历史 intents 没有 `policy_decisions`，不进入评测；评测从升级后开始积累 |
| Android 升级 | 覆盖安装即可；配对凭据与设置保留；探针默认开启 |
| 服务端升级 | 重启后自动执行 002 迁移；评测接口在无数据时返回 `latest: null` |
| 多租户 | **MED-7（阻断）**：`UPDATE policies` 未带 `account_id`；`sit_default` 等固定 ID 在多账户下也有主键冲突风险。未修复 |
| 回滚 | C1 不可执行（HIGH-5）；C2 部分可执行（MED-8）。见 §2.7 / §3.10 |

---

## 6. 验证记录

| 项 | 结果 |
|---|---|
| Python 测试 | **40 项通过**（新增增量消费、unseen、闸值回滚、注销 purge、跨账户隔离、设备仲裁、用户会话、记忆写入、承诺提醒、定时投递、记忆增强、草稿收件箱与生命周期、ACT 投递后保持 pending、探针配置审计回执、发现回路组合/周期/前导挖掘） |
| Android 编译 | `./gradlew :app:compileDebugKotlin --offline` 通过 |
| 评测指标冒烟 | CD=5, FA=3, MN=3, NR=5 → Precision/Recall/F1=0.625，闸值保持 0.30 |
| 闸值上调 | 1 CD / 7 FA → Precision < 0.3 → 闸值 0.30→0.40 |
| 闸值下调 | 8 CD / 10 MN → Recall < 0.5 → 闸值 0.30→0.25 |
| 增量消费 | 同一批决策第二次评测 delta=0，不重复计罚 |
| 真实库复跑 | 首次消费 23 条决策（CD=5/FA=6/MN=3/NR=9），Precision=0.4545 → 闸值 0.30→0.35；第二次 `delta=0`、`gate_reason=no_new_samples` |
| 投递感知 FA | 过期且无 `sent_at_ms`/屏幕证据 → unseen，不计 FA |
| 闸值回滚 | 重置后 gate=0.30，下一次评测不反弹 |
| 注销 purge | 新表与 `eval_*` kv 清零 |
| 多租户 | `situations/policies` 复合主键迁移通过；`sit_default` 在两个账户下各自独立 |
| 用户会话 | 配对确认后签发 7 天用户会话；端到端验证：用户会话删除记忆 `200`，设备凭据删除 `403` |
| 记忆闭环 | 对话说“记住…”落库去重；App 记忆页展示并支持有用户会话时删除 |
| 承诺提醒 | “提醒我明天下午3点开会”先生成 ACT 草稿（`commitment.create`，`due=次日15:00`）；确认接口创建承诺并写记忆引用；重复确认不重复创建 |
| ACT 草稿确认 | `Intent.action/action_json` 随协议下发；设备凭据确认返回 403，用户会话确认 200；确认后回传 `REPLIED(draft_confirmed)`；模拟器通知已验证标题“她起草了一个待办”与“确认执行/先不用”两个动作 |
| 草稿收件箱 | `GET /api/v1/drafts` 列出未过期草稿；确认按 `intent_id` 使用服务端参数并置 `acked`；取消置 `cancelled`；重复确认/过期返回 404 |
| 定时投递 | `cautious` 下意图 `scheduled_at = created_at + 10min`，outbox 到点前不发送；`/api/v1/metrics` 与状态页返回突变覆盖率与平均决策提前量（真机数据：2 次突变、覆盖 100%） |
| 记忆增强 | LLM 抽取解析/去重测试通过；本地向量检索能按“周报”命中对应记忆并排除无关项；历史记忆启动回填 embedding |
| 设备仲裁 | 必需能力命中、在线/近 5 分钟心跳、0.05 分差低侵入度优先均有测试 |
| dev 端点 | `/api/v1/dev/*` 路由不存在 |
| gate_reason | 新增 `dead_band / cooldown / insufficient_delta / stale_decay` |
| 模拟器复跑 | 新 APK 安装启动；状态页探针注册 6 个，usage/screen/env/motion/notif 运行，audio 关闭 |
| HIGH-1 行为 | `tools/verify_notif_privacy.py` 自动化闭合：开关开→注入系统通知→`notif.meta` +1；开关关→注入→40s 内 0 条；脚本输出 PASS |
| 低电量暂停 | 模拟器 `dumpsys battery` 置 5%/放电：usage.app、motion 显示“低电量暂停”，screen/env/notif 保持运行；`battery reset` 后自动恢复（截图 24） |
| 远端麦克风拒绝 | 按协议下发 `probe.audio.enabled=true`：设备日志 `remote audio enable rejected`，状态页 audio 仍“已关闭”（截图 25） |
| 配置回执（MED-6） | 修复 `ingest.py` 中 `log` 命名冲突；`sys.probe_config` 事件入库并写 `audit_log(probe.config)`，新增 pytest 回归 |

截图证据：

- `../.screenshots/13-probes.png`
- `../.screenshots/14-probes-battery.png`
- `../.screenshots/15-probe-config.png`
- `../.screenshots/16-probes-after-fix.png`
- `../.screenshots/17-memory.png`
- `../.screenshots/18-memory-filled.png`
- `../.screenshots/19-commitments.png`
- `../.screenshots/20-act-draft.png`
- `../.screenshots/21-prediction.png`
- `../.screenshots/17-probes-all.png`
- `../.screenshots/24-probe-low-battery.png`
- `../.screenshots/25-probe-remote-audio.png`
- `../.screenshots/12-evaluation.png`

---

## 7. 风险与未决项

### 7.1 风险（按审计结论更新）

| 风险 | 影响 | 现状/缓解 |
|---|---|---|
| HIGH-1 notif 开关失效 | 用户关闭通知探针后仍上报，隐私承诺失效 | 未修复；需 emit/onNotification 守卫 + 监听器尊重 enabled |
| HIGH-2 注销残留 | 评测表与 eval kv 不随账户删除，`evaluation_runs` 无 TTL | 未修复；阻断 |
| HIGH-3 dev 评测弱鉴权 | 设备 token 可反复调闸，造成消音 DoS/指标操纵 | 未修复；需 `require_user` + 生产禁用 + 限频 |
| HIGH-4 默认 token/CORS | 知默认值者可获用户权限（含 HMAC 导出） | 既有缺陷，未修复；启动强制随机 token、收紧 CORS |
| HIGH-5 回滚无来源 | 无法回退 C1，只能前向修复 | 未修复；需建立 git 或归档原源码 |
| HIGH-6 评测动力学 | FA 偏差、单向棘轮、样本饥饿冻结、14 天窗重复计罚 | 未修复；**D1 已选方案 B**（增量消费/探索/衰减/版本留痕） |
| 代理标签噪声 | Precision/Recall 失真 | 关键词规则透明；后续接语义评审 |
| MN 归因低估 / NR 灌水 | Recall 偏高、accuracy/FA 率失真 | 文档披露；UI 需说明“代理标签” |
| 评测与 bandit 叠加 | 同一处境权重被两次调整 | 小步长、上下限、审计；建议统一更新器 |
| 评测窗口内策略变化 | 指标混合不同策略版本 | 未记录 `policy_version`（HIGH-6） |
| 过期/投递失败按 FA | 离线、锁屏高估误报 | 需投递/交互证据；D1 方案 B 必须落地 |
| MED-5 远端开麦克风 | 无新同意开启麦克风 | 未修复；生产阻断 |
| MED-6 配置不入审计 | 违反设计 §8.6 | 未修复；生产阻断 |
| MED-7 跨账户策略更新 | 可能改到其他账户的 policies | 未修复；阻断 |
| MED-8 闸值回滚无入口 | 重置不持久 | 未修复 |
| 探针管理器未集中调度 | 采样节律不可统一控制 | 当前按探针自管 |
| 探针配置无权限校验 | 远端可关闭关键探针 | 仅接受已注册探针；生产需签名/授权 |
| 探针配置依赖匿名 MQTT | 本机任意进程可下发配置 | 生产必须 TLS + 每设备 ACL |
| “透明窗”被当作机制 | 审计指出 UI 只读披露 ≠ 机制层护栏 | 文档已改为“UI 披露”，不再作为缓解依据 |

### 7.2 未决项（带阻断标记）

1. **【已决 D3，待实现】`evaluation_runs` 保留 180 天**；注销 purge 仍需补新表与 `eval_*` kv（HIGH-2）。
2. 是否引入 LLM / Reward Model 做“提案内容相关性”评审，替代纯行为标签。
3. **【阻断 HIGH-6】** 记录 `policy_version` 与决策时的 gate/weight 快照，以区分策略版本。
4. **【阻断 HIGH-6】** 评测权重调整与原有 EMA/bandit 的职责边界，合并为单一更新器。
5. MN 的需求谓词是否改为可配置的语义分类器。
6. 探针是否改为 AWARE 式集中 ticker。
7. 是否补充 AWARE 的原始传感器探针（加速度、陀螺仪等）；当前为保护带宽与隐私未做。
8. **【阻断 HIGH-6】** FA 必须有投递与交互证据（sent ack / TTL 内 screen-on），否则单列 unseen，不计 FA。
9. **【阻断 HIGH-6】** 评测只消费增量样本，记录已消费的 decision id/ts。
10. **【阻断 HIGH-6】** 闸值衰减、闸下小概率探索或对照处境，作为冻结逃逸路径。
11. **【阻断 HIGH-4】** 默认 `dev-user-token` 必须移除或启动强制随机；CORS 收紧。
12. **【阻断 HIGH-5】** 建立 git 或归档原采集器源码，否则回滚只能改写为“仅前向修复”。
13. `gate_reason` 增加 `stable / dead_band` 等语义，避免稳定带误标样本不足。
14. 多租户 `policies` 主键与 `UPDATE ... WHERE account_id` 修正（MED-7）。

---

## 8. 审计检查清单（含审计结论）

| # | 清单项 | 审计结论 | 依据 |
|---|---|---|---|
| 1 | 变更范围一致、无夹带 | 部分通过 | 无范围外功能；§10 文件清单漏 4 个接线文件（MED-10） |
| 2 | 不上报原始数据、不做端侧开口判断 | 通过 | 探针边界与 IntentExecutor 职责 |
| 3 | 只增不改、迁移向前兼容、回滚保留新表不影响旧逻辑 | 通过 | 002 仅 CREATE；旧路径零引用新表 |
| 4 | 闸值上下限、样本门槛、审计与回滚路径 | 部分通过 | 上下限/门槛/审计通过；回滚未落地（HIGH-5、MED-8） |
| 5 | 代理标签局限在 UI 与文档如实披露 | 部分通过 | UI 已披露；文档漏 failed 计 FA、关键词误判、冻结吸引子、重复计罚（HIGH-6） |
| 6 | 评测不读取/持久化不该保留的内容 | **不通过** | HIGH-2 注销残留；details_json 本身干净 |
| 7 | 低电量策略不误停关键采集 | 部分通过 | 只暂停 batterySensitive；重连绕过、env 连带失效（MED-2/3） |
| 8 | Manifest 与真实能力一致 | 通过 | 8 能力注册表生成 + fallback |
| 9 | technical-design.md 同步更新 | 需执行 | §9 九位置属实，但清单需补 §4.1 / §2 / §11（MED-9） |

---

## 9. 对 technical-design.md 的修改建议

审计通过后，建议同步以下位置：

1. **§4.5 表达策略**：增加 `eval_gate` 字段与闸值规则。
2. **§4.10 三个回路**：增加“评测回路”及其输入/输出/护栏。
3. **§5.1 Android 模块**：目录树加入 `probe/`，`sensors/` 改为系统绑定适配器。
4. **§5.2 权限与合规**：补充探针级低电量暂停与远端配置。
5. **§6 数据模型**：加入 `policy_decisions`、`evaluation_runs`。
6. **§12 施工顺序**：在阶段 6 增加“评测回路”子项。
7. **§13 可观测性**：加入 CD/FA/MN/NR、Precision/Recall/F1、闸值曲线。
8. **§3.4 下行消息**：说明设备端对 `ConfigUpdate` 的实际消费字段。
9. **ADR**：新增 P1–P5、E1–E4 决策记录（或引用本文件）。
10. **§4.1 模块表**：learning 改为 Feedback 第一消费者，evaluation 为第二消费者。
11. **§2 架构图**：加入 evaluation 回路与 probe 注册表。
12. **§11 mind 目录树**：加入 `evaluation.py`，并保持模块表/架构图/目录树三处一致。

---

## 10. 文件清单

心智服务：

- `../virtual-companion/mind/app/evaluation.py`
- `../virtual-companion/mind/app/policy.py`
- `../virtual-companion/mind/app/ingest.py`
- `../virtual-companion/mind/app/runtime.py`
- `../virtual-companion/mind/app/api.py`
- `../virtual-companion/mind/migrations/002_evaluation.sql`
- `../virtual-companion/mind/tests/test_mind.py`

Android：

- `../virtual-companion/android/app/src/main/java/com/vc/companion/probe/SensorProbe.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/probe/ProbeManager.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/probe/probes/*.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/service/CompanionService.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/port/MqttPort.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/sensors/CompanionNotificationListener.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/sensors/ActivityReceiver.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/ui/Screens.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/core/SettingsStore.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/AppGraph.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/MainViewModel.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/core/Models.kt`
- `../virtual-companion/android/app/src/main/java/com/vc/companion/core/ApiClient.kt`

工具：

- `../virtual-companion/tools/seed_evaluation.py`

---

## 11. 审批记录（审计后）

| 角色 | 结论 | 日期 | 备注 |
|---|---|---|---|
| 设计审计 | **有条件通过** | 2026-12-04 | 声明与代码高度一致；完成 §9 文档同步与 §12 决策后通过 |
| 安全/隐私审计 | **不通过** | 2026-12-04 | HIGH-1/2/3/4 修复 + 生产阻断兑现后复审 |
| 工程负责人 | **不通过** | 2026-12-04 | HIGH-5/6、MED-7/8 修复后复审；评测回路 D1 选方案 B，需完整修复 |

**复审门槛**：6 项 HIGH + MED-5/6/7/8 全部关闭；HIGH-6 按方案 B 验收；HIGH-5 回滚来源落实。

---

## 12. 审计响应与修复计划（v1.3 已执行）

> 本节记录已执行的修复与验收证据；复审以第 13 节为准。

### 12.1 P0 阻断修复（已执行）

| 发现 | 已执行动作 | 验收证据 |
|---|---|---|
| HIGH-1 | `SensorProbe.emit()` 增加 `running && !pausedByPolicy` 守卫；`NotificationProbe.onNotification()` 前置守卫；`onListenerConnected` 尊重 enabled | `:app:compileDebugKotlin` 通过；关闭 notif 后 emit 直接返回 |
| HIGH-2 | purge 补 `policy_decisions / evaluation_runs / evaluation_consumed / evaluation_state / pairing_sessions / feature_stats / audit_log` 与 `eval_*` kv；`evaluation_runs` 180 天 TTL；补 `test_purge_removes_evaluation_residue` | pytest 19 项通过 |
| HIGH-3 | 删除全部 `/api/v1/dev/*`；`test_dev_endpoints_are_removed` 断言无 dev 路由 | pytest 通过 |
| HIGH-4 | 移除默认 `dev-user-token`；未配置时每次启动生成随机令牌并写入 `0600` 文件；CORS 默认空、按 `MIND_CORS_ORIGINS` 白名单；token 比较改 `compare_digest` | `config.py` / `api.py` |
| HIGH-5 | `virtual-companion/` 建立 git 基线，提交 `8578411`；`data/ .venv/ .toolchain/ build/` 已忽略 | `git log` 可检出 |
| HIGH-6 | 方案 B：增量消费台账、投递感知 FA（unseen 单列）、闸值冷却/衰减/闸下探索、`policy_version` 与 gate/weight 快照、Learning 单一权重写者 | `test_evaluation_consumes_incrementally`、`test_expired_without_delivery_is_unseen`、`test_reset_gate_is_persistent` 通过 |
| MED-5 | 远端 `probe.audio.enabled=true` 返回 `ignored_remote_enable`，不开启麦克风 | `ProbeManager.applyConfig` |
| MED-6 | 设备把配置应用结果作为 `sys.probe_config` 事件上行，ingest 写入 `audit_log` | `ingest.py` |
| MED-7 | `policies` / `situations` 主键升级为 `(account_id, ...)`；所有读写带账户条件；新增跨账户隔离测试 | `test_situations_and_policies_are_account_scoped` 通过 |
| MED-8 | 新增 `POST /api/v1/evaluation/rollback`；重置清零累计并持久化，下一轮不反弹 | `test_reset_gate_is_persistent` |

### 12.2 P1 一致性修复（已执行）

- MED-1：Audio/Motion 的 `interval_ms` 实际生效。
- MED-2：探针在服务启动时即开始采集，不再等待 MQTT；重连 `startAll()` 不启动低电量暂停中的 batterySensitive 探针。
- MED-3：电量监听由 `ProbeManager` 自己持有，EnvProbe 关闭后策略仍生效。
- MED-4：`gate_reason` 区分 `dead_band / cooldown / insufficient_delta / insufficient_samples / stale_decay`。
- MED-12：Android 评测卡片增加 NR 累积说明。
- LOW-2：配置回执记录钳制后的值；未知 enabled 值标记 `ignored_invalid`。
- LOW-3：样本提示改用 `CD + FA < 8`，与闸值门槛同口径。
- LOW-5：移除未使用的 `HIGH_SAMPLING_RATE_SENSORS` 权限。
- LOW-6：`sender_hmac` 截断长度从 32bit 提升到 64bit。
- LOW-7：明文流量仅 debug 构建放行；release 的 `network_security_config` 禁止明文。
- §9 的 12 处 `technical-design.md` 同步已完成。

### 12.3 已定决策与实施后果

| 决策 | 结果 | 实施后果 |
|---|---|---|
| D1 HIGH-6 | 方案 B（完整修复） | 增量消费、投递感知 FA、探索/衰减、版本留痕均已落地；不接受“只读降级”作为关闭路径 |
| D2 HIGH-5 | 允许 git / 归档 | 已建立 git 基线，可检出回退来源 |
| D3 保留期 | `evaluation_runs` 180 天 | 维护任务独立清理；注销 purge 已覆盖 |
| D4 dev 端点 | 全部下线 | `/api/v1/dev/*` 已删除；App“让她说一句”已移除；CLI 改为本地直连数据库 |

### 12.4 仍需确认

1. 方案 B 的复审口径是否接受“增量消费 + 投递证据 + 探索/衰减”三项同时满足。

---

## 13. 复审前置检查

- [x] HIGH-1 notif 关闭后零上报，且有自动化测试或可复现脚本。
- [x] HIGH-2 注销 purge 覆盖新表与 kv，`evaluation_runs` TTL 生效。
- [x] HIGH-3 **所有 dev 端点已下线**（或仅 debug 构建且限频），设备 token 无任何 dev 权限。
- [x] HIGH-4 默认 token/CORS 修复。
- [x] HIGH-5 **git/归档已建立**，回滚来源可检出。
- [x] HIGH-6 **方案 B 已落地**：增量消费、投递感知 FA、探索/衰减、`policy_version` 留痕，并有对照/回退证据。
- [x] MED-5/6/7/8 关闭（含 `situations/policies` 复合主键升级）。
- [x] §9 的 12 个同步位置全部合入 technical-design.md。
- [x] 重新运行 pytest 与模拟器联调，更新本文件 §6 证据。

**复审待办**：无。三项行为证据已补齐：notif 开关自动化脚本 PASS（开=有、关=0）、低电量暂停/恢复、远端麦克风开启被拒；MED-6 配置回执的命名冲突已修复并回归测试。
