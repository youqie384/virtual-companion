# 虚拟伙伴智能体 · 技术设计文档

| 项 | 内容 |
|---|---|
| 版本 | v2.1（依据 2026-12-04 复审报告修订） |
| 日期 | 2026-12-04 |
| 状态 | 端口层定稿；心智层完成第二轮设计 |
| 目标部署 | 云端（多租户预留） |
| 开发部署 | 本机电脑（Android 模拟器验证） |
| 第一具身体 | Android App |

---

## 0. 文档定位与决策记录

### 0.1 这份文档描述什么

描述**终态架构**。产品不做功能裁剪式 MVP；但下面几样东西有明确编号，与"产品版本"是两回事：

- **协议版本**：`port.v1`，端口协议的大版本，升级即不兼容。
- **消息 schema 版本**：`schema_version`，消息体字段的修订号，向后兼容。
- **施工阶段**：编号 1–12，是依赖顺序，不是功能取舍。

> 措辞约定：说"不分版本"时，指**产品不做砍功能的 MVP**；说 v1 时，指**端口协议的 v1**。二者不要混用。

### 0.2 架构决策记录（ADR）

审计指出多处对头脑风暴决策的偏离未记录。这里统一补上，避免施工队把取舍当成疏漏。

| ADR | 决策 | 理由 | 推翻了什么 |
|---|---|---|---|
| A1 | 心智唯一、决策集中 | 多身体各自决策会分裂成多个"她"，陪伴的核心幻觉消失 | 推翻"端侧跑高频时机判断"的原始设想 |
| A2 | 不预设信号，**全自动加权** | 用户明确要求；用可审计、可回滚、有上限的护栏替代人工确认 | — |
| A3 | 权限**渐进申请**，不开机全量 | Android 特殊访问（使用情况、通知监听）无法批量授予；Play 政策限制精确闹钟与电池白名单 | 推翻"开机即全量授权" |
| A4 | 遗忘语义 = **账户注销即全删** | 权威库在服务端，不在手机上；"卸载即焚"在架构上不成立 | 推翻"卸载即焚"文案 |
| A5 | **不做设备侧离线兜底** | 心智是远程服务，联网即用；开发期电脑关机不是产品场景 | 推翻三层职责中的"本地降级" |
| A6 | 第一阶段**只做文本对话** | 降低施工量；TTS 与音频链路待选型 | 推迟 WebRTC |
| A7 | 无障碍自动化推迟 | 合规与稳定性成本高；ACT 先产出草稿 | 推迟原定执行路径 |
| A8 | 按**云端**标准设计安全，本机仅开发 | 避免"迁云后升级"的二次返工 | 修正原 LAN 威胁模型 |
| P1–P5 | Android 采集层吸收 AWARE 式探针契约：自描述探针 + 注册表 + 低电量策略 + 远端配置（仅 enabled/interval/floor） | 统一 6 个零散采集器的生命周期与状态，能力清单与实现一致 | 不改端口协议；采样循环仍由各探针持有 |
| E1–E4 | 评测回路只消费增量决策；FA 需投递证据；闸值有衰减与闸下探索；`policies` 权重只由 Learning 更新，评测只更新全局闸值 | 避免历史样本重复计罚、样本饥饿冻结与双重调整 | 不接受"只读降级"作为 HIGH-6 的关闭路径 |

### 0.3 与审计的对应关系

v2.0 针对首轮审计的 C1、H1–H14、M1–M12、L1–L13 逐条修订，核心变化是**三个学习回路从"只有存储"补成"有机制、有载体、有回滚"**。

v2.1 针对复审的 v2.1-H1–H6、v2.1-M1–M7、v2.1-L1–L6 逐条修订。核心变化：**上行应用层回执、用户（人）认证、表结构与协议对齐、删除承诺与备份对齐**。

---

## 1. 设计目标与非目标

### 目标

- **一个心智，多个身体**：人格、记忆、处境库、信号权重只在账户层存在一份。
- **端口稳定**：新设备只需实现协议，不改心智服务。
- **感知分布式 / 决策集中式 / 表达本地化**。
- **三个学习回路真实闭环**：信号发现、处境识别、表达策略都能从数据里长出来，并且可解释、可回滚。
- **可解释、可审计、可遗忘**。

### 非目标

- 不做多用户社交关系；但数据模型按多租户预留 `account_id`。
- 不做跨用户训练。
- 不做 iOS。
- 不做常驻录音上传。
- 不做设备侧离线自治（见 ADR A5）。
- 不用心理构念做医学判断（见 4.2 的效度声明）。

---

## 2. 总体架构

```
                        ┌───────────────── 心智服务（云端） ─────────────────┐
                        │                                                    │
  Upstream ───────────► │ ingest ──► events / event_catalog / dedupe          │
  (manifest/events/     │   │                                                │
   feedback/heartbeat)  │   ├──► world-model ◄──── feature-registry          │
                        │   │         │                                      │
                        │   │         ▼                                      │
                        │   ├──► situation-engine ──► policy ──► routing ──┐ │
                        │   │            ▲              ▲                   │ │
                        │   │            │              │                   ▼ │
                        │   │      feature-discovery    learning ◄──── feedback
                        │   │            │              │                   ▲ │
                        │   │            └──► signal_weights ──┘            │ │
                        │   │                        evaluation ◄── decisions │ │
                        │   │                            │ (gate/weights)   │ │
                        │   │                                  outbox ───────┘ │
                        │   │                                                │
                        │   ├──► dialogue ◄──► trait-model / memory          │
                        │   └──► actuator                                    │
                        │                                                    │
                        │  registry · api(HTTP/WS) · audit                   │
                        └─────────────────┬──────────────────────────────────┘
                                          │  接入端口（唯一耦合面）
                    ┌─────────────┬───────┴───────┬──────────────┐
                    │             │               │              │
              Android App      桌面设备        可穿戴         自制硬件
              （第一具身体）    （待接入）     （待接入）      （预留）
```

身体侧由 `ProbeManager` 维护探针注册表；心智侧由 `evaluation` 消费 `policy_decisions` 与 `feedback`，只调整全局闸值。

**约束**：心智与设备之间只有端口这一条通路。设备不直连数据库、不直连 LLM、不互相通信。

### 三层职责

| 层 | 职责 | 明确不做 |
|---|---|---|
| 心智层 | 状态融合、信号发现、处境识别、策略、对话、记忆、任务 | 不关心设备硬件 |
| 端口层 | 封装、鉴权、版本/能力协商、时钟与去重 | 不含业务判断 |
| 身体层 | 采集事件、执行意图、缓存与重连 | 不做人格判断；**不做离线兜底**（ADR A5） |

---

## 3. 接入端口协议

### 3.1 三条设计原则

**原则一：只上报事件，不上报原始数据。**

设备先在本地把原始信号转成结构化事件。同时解决隐私、带宽、异构三件事。

**原则二：只下发意图，不下发形式。**

云端给 `text / tone / priority / expires_at`，具体用声音、通知还是震动，由设备按能力决定。

**原则三：接入先报能力。**

设备上线发 capability manifest，云端据此决定能否派活。

### 3.2 消息封装

```protobuf
// proto/port/v1/envelope.proto
syntax = "proto3";
package port.v1;

message Upstream {
  string msg_id         = 1;  // ULID，幂等去重键
  string account_id     = 2;
  string device_id      = 3;
  uint64 sent_at_ms     = 4;  // 发送时刻，仅排障与去重，不参与融合
  uint32 schema_version = 5;
  oneof body {
    CapabilityManifest manifest  = 10;
    EventBatch         events    = 11;
    Feedback           feedback  = 12;
    Heartbeat          heartbeat = 13;
  }
}

message Downstream {
  string msg_id         = 1;
  string account_id     = 2;
  string device_id      = 3;
  uint64 sent_at_ms     = 4;
  uint32 schema_version = 5;
  oneof body {
    Intent       intent   = 10;
    ConfigUpdate config   = 11;
    CapabilityRequest request = 12;
    TimeSync     time_sync = 13;
    Ack          ack      = 14;
  }
}
```

**压缩（修复 H5）**：消息体内**不再有** `gzip` 字段。压缩是传输层的事，用 MQTT 5 PUBLISH 属性带外标示：

- `Content Type = application/x-protobuf`
- `Payload Format Indicator = 0`（二进制；PFI=1 声明 UTF-8，用于 protobuf 是协议错误，修复 v2.1-H1）
- `User Property: content-encoding = gzip`

接收顺序固定为**先读属性 → 按需解压 → 再解析 protobuf**。broker 不解析 payload，只转发。

**身份字段去重（修复 L5）**：内层消息不再重复 `device_id` / `intent_id`，只保留 envelope 中的版本。唯一例外是 `Feedback` 显式携带 `device_id` 供服务端校验归属（修复 v2.1-H5 措辞对齐）。

### 3.3 上行消息

```protobuf
message CapabilityManifest {
  string form_factor      = 1;  // phone | desktop | wearable | vehicle | custom
  string fw_version       = 2;
  repeated SensorCapability   sensors   = 3;
  repeated ActuatorCapability actuators = 4;
  PresencePolicy presence = 5;
}

message SensorCapability {
  string capability = 1;  // 见 3.5 的统一命名空间
  uint32 sample_hz  = 2;  // 0 表示事件驱动
  bool on_device_model = 3;
}

message ActuatorCapability {
  string capability   = 1;  // speech.tts | display.text | haptic | led | widget | notification
  uint32 max_len      = 2;
  bool interruptible  = 3;
}

message PresencePolicy {
  enum Mode { ALWAYS_ON = 0; FOREGROUND_ONLY = 1; SCHEDULED = 2; }
  Mode mode = 1;
  repeated uint32 active_hours = 2;
  uint32 battery_floor_pct = 3;
  uint32 duty_cycle_pct = 4;
}

message EventBatch {
  repeated Event events = 1;
}

message Event {
  string event_id    = 1;
  uint64 ts_ms       = 2;  // 事件发生时刻，已用 offset 校正，融合基准
  uint64 duration_ms = 3;
  string type        = 4;  // 开放命名空间，见 3.5
  map<string,string> attrs = 5;
  float  confidence  = 6;
  string local_ctx   = 7;  // 仅作聚类输入特征，不参与处境判定（修复 L9）
}

message Feedback {
  string intent_id = 1;
  string device_id = 2;      // 显式携带，服务端校验归属（修复 M6）
  enum Reaction {
    IGNORED = 0; OPENED = 1; REPLIED = 2; DISMISSED = 3; COMPLAINED = 4;
  }
  Reaction reaction = 3;
  uint32 latency_ms = 4;
  string note = 5;
}

message Heartbeat {
  uint64 device_monotonic_ms = 1;
  uint64 device_wall_ms = 2;
  uint32 battery_pct = 3;
  uint32 queue_depth = 4;
}
```

`Heartbeat` 的唯一定义在此（修复 H8 的"引用了未定义消息"）。它承担**时钟校正**，不承担在线判定。

### 3.4 下行消息

```protobuf
message Intent {
  IntentKind kind   = 1;
  string text       = 2;
  string tone       = 3;
  uint32 priority   = 4;
  uint64 expires_at_ms = 5;   // 绝对时间，服务端基准（修复 H7）
  repeated string required_caps = 6;
  string dedupe_key = 7;      // 跨重试幂等键
  string situation_id = 8;
  string state_id = 9;        // 可解释链：Intent → state → evidence（修复 H4）
  repeated string evidence = 10;
  string action = 11;         // ACT 草稿工具名：commitment.create / todo.create
  string action_json = 12;    // 已校验参数；旧客户端忽略

  enum IntentKind {
    SPEAK = 0; NOTIFY = 1; ASK = 2; ACT = 3; HINT = 4;
  }
}

message ConfigUpdate {
  map<string,string> kv = 1;  // 例：kv["report_interval_ms"]="30000"
}

设备端当前实际消费的键：`probe.<id>.enabled`、`probe.<id>.interval_ms`、`battery_floor_pct`。未知键忽略；`probe.audio.enabled=true` 被拒绝，麦克风只能由本地用户开启。应用结果作为 `sys.probe_config` 事件上行，服务端并入 `audit_log`。

message CapabilityRequest {
  string reason = 1;
  repeated string capabilities = 2;
  uint64 expires_at_ms = 3;
}

message TimeSync {
  uint64 server_wall_ms = 1;
  uint64 echo_device_monotonic_ms = 2;
  int64  offset_ms = 3;
}

// 上行应用层回执（修复 v2.1-H2）
// QoS 1 的 PUBACK 只表示 broker 已收，不代表 ingest 接受
message Ack {
  string ack_msg_id = 1;  // 对应的 Upstream.msg_id
  Result result = 2;
  string reason = 3;      // REJECTED / THROTTLED 时给出机器可读原因

  enum Result {
    OK = 0;         // 已落库，设备可淘汰缓冲条目
    REJECTED = 1;   // 校验失败（3.5 / 8.5），重发无意义，淘汰并记本地日志
    THROTTLED = 2;  // 限流，指数退避重发
  }
}
```

**上行回执契约（修复 v2.1-H2）**：服务端对每条 Upstream 回 `Ack`；设备侧缓冲条目必须等到 `Ack{OK|REJECTED}` 或超过 24h 容量上限才淘汰，不能只凭 PUBACK 淘汰。未收到 Ack 的按 QoS 1 重传，服务端 `dedupe` 表兜底幂等。毒消息（REJECTED）不反复重传堵队列。

**ttl 的执行点（修复 H7）**：

1. 服务端用**绝对** `expires_at_ms`，不再用时长。
2. 下发时设置 MQTT 5 `Message Expiry Interval` = 剩余秒数，broker 到期即丢。
3. outbox 每次重试前检查过期，过期直接丢弃并记 `status=expired`。
4. 设备接收后二次校验（用校正后的时钟），过期则不执行。
5. `dedupe_key` 是跨重试幂等键，窗口 = 该 Intent 的剩余有效期。

### 3.5 事件命名与开放扩展（修复 M8）

**统一命名空间：`域.对象`**。能力清单与事件类型共用同一套名字，不再两套。

| 能力 / 事件 | attrs 示例 |
|---|---|
| `usage.app` | `{pkg:"com.tencent.mm", fg_ms:"120000"}` |
| `notif.meta` | `{app:"com.tencent.mm", sender_hmac:"a3f..", priority:"high"}` |
| `motion.activity` | `{activity:"still", confidence:"0.82"}` |
| `motion.step` | `{count:"312"}` |
| `audio.energy` | `{db:"-42", window:"5000"}` |
| `audio.scene` | `{class:"speech_near", confidence:"0.7"}` |
| `env.light` | `{lux:"180"}` |
| `power.battery` | `{pct:"38", charging:"false"}` |
| `net.wifi` | `{ssid_hmac:"7c2..", band:"5g"}` |
| `input.rhythm` | `{deletes_per_min:"14", chars_per_min:"90"}` |
| `sys.screen` | `{on:"true", unlocked_ms:"420"}` |
| `sys.alarm` | `{snooze_count:"2"}` |

扩展规则：

1. 未知 `type` **必须存储**，不丢弃，进入发现任务的候选池。
2. 新类型不需要服务端发版。
3. `event_catalog` 记录首现时间、量级、取值分布。
4. 命名只要求 `域.对象` 形态。
5. **`attrs` 有硬约束**（修复 M6）：单条消息 ≤ 64KB；解压后 ≤ 1MB；禁止二进制 blob；值为字符串且长度 ≤ 1KB；服务端做类型与大小校验，拒绝不合法消息。

### 3.6 版本与兼容（修复 M9 / B3）

两个版本号职责分离：

| 字段 | 含义 | 何时变 |
|---|---|---|
| `protocol_version` | 端口协议大版本。**不在信封中**，由主题 `v1/` 与 `package port.v1` 承载（修复 v2.1-L1） | 破坏性变更 |
| `schema_version` | 消息体字段修订号 | 兼容性变更（只加字段） |

协商：服务端维护 `[min_supported, current]`。`schema_version` 低于下限 → `ConfigUpdate{kv["force_upgrade"]="true"}`；`protocol_version` 不匹配 → 拒绝连接。

**Protobuf 演进规则（修复 B3）**：不是"只增不删"，而是**删字段时必须同时 `reserved` 字段号和字段名，永不复用**。

```protobuf
reserved 4, 5;
reserved "old_field_name";
```

### 3.7 传输、主题与 Presence 状态机（修复 H8 / B1）

| 用途 | 协议 |
|---|---|
| 事件上行 / 意图下行 | MQTT 5 over TLS，QoS 1 |
| 文本对话 | HTTP + WebSocket（第一阶段不含语音） |
| 历史 / 记忆 / 设置 | HTTP |

主题：

```
v1/{account_id}/{device_id}/up
v1/{account_id}/{device_id}/down
v1/{account_id}/{device_id}/presence   # retained
```

**Presence 状态机**（这是 MQTT 5 的坑，必须写清）：

1. CONNECT 成功后，客户端立即向 `presence` 发布 **retained** payload `online`。
2. CONNECT 时注册遗嘱：topic = `presence`，payload = `offline`，`retain = true`，`Will Delay Interval = 10s`。
3. **正常断开前，客户端必须先主动发布 retained `offline`，再 DISCONNECT。** 因为 MQTT 5 规定 Reason Code 0x00 的正常断开会删除遗嘱、不发布遗嘱——这正是"假在线"的根因。
4. 重连后发布 `online` 覆盖。
5. 在线状态的**唯一真源是 presence 主题**；`devices.last_seen` 只是派生缓存，不参与路由判断。
6. 凭据吊销时，服务端经 broker 管理接口清除该设备的 retained presence 并断开其连接，避免残留"假在线"（修复 v2.1-L3）。

**在线判定不重复做**：presence 负责在线，MQTT keepalive 负责链路，Heartbeat 只负责时钟与队列深度。三者职责不重叠。

### 3.8 时钟、去重与迟到数据（修复 H6 / B2）

**双时间戳**：

- `Event.ts_ms` = 事件发生时刻，**融合与聚类的唯一基准**。
- `sent_at_ms` = 信封发送时刻，只用于排障与去重。

**时钟校正**（简化 NTP）：

```
设备每 10 分钟发 Heartbeat{device_monotonic_ms, device_wall_ms}
服务端回 TimeSync{server_wall_ms, echo_device_monotonic_ms, offset_ms}
设备：rtt = now_monotonic - echo_device_monotonic_ms
      offset = ((server_wall_ms - device_wall_ms) + ...) / 2   // 简化式
```

设备维护 `offset`，所有事件 ts 用校正后的墙钟。

**去重**：`dedupe(msg_id PRIMARY KEY, first_seen_ms, expire_ms)` 持久化落库，TTL 7 天（> 端侧 24h 缓存窗口）。不能只用内存 LRU。

**双路径（关键）**：

| 路径 | 判定 | 行为 |
|---|---|---|
| 实时 | `ts_ms >= watermark` | 增量更新 world-model，**可触发 policy 评估** |
| 回补 | `ts_ms < watermark` | 只写 events、重算对应历史 states 段、更新聚类统计；**绝不触发主动表达** |

`watermark = max_event_ts - 30min`，**按账户计算**（修复 v2.1-L2）。时钟校正置信度不足的设备，其事件一律按回补处理，避免脏时钟污染实时路径。这条保证"断网 24 小时后重连"不会让她说出昨天该说的话。

---

## 4. 心智服务

### 4.1 模块划分（修复 H9）

| 模块 | 输入 | 输出 | 说明 |
|---|---|---|---|
| `ingest` | Upstream | events, feedback(raw) | 校验、去重、落库；**不做业务判断** |
| `learning` | feedback, intents, states | policies/situations/signal 权重 | **Feedback 的唯一消费者，也是 `policies.weight` 的唯一写者** |
| `evaluation` | policy_decisions, feedback, messages | evaluation_runs, eval 闸值 | **第二消费者**：只读决策与反馈，只更新全局闸值，不改 `policies.weight` |
| `feature-discovery` | event_catalog, events, feedback | signal_candidates → signal_weights | 每日离线任务 |
| `world-model` | events + feature-registry | StateVector | 融合 |
| `situation-engine` | StateVector 序列 | situation_id 与权重 | 聚类 |
| `policy` | situation + state + 策略表 | Intent 候选 | 决策 |
| `routing` | Intent + 在线设备 | device_id | 仲裁 |
| `outbox` | Intent + device | Downstream | 下发、重试、过期丢弃 |
| `dialogue` | 用户消息 + 上下文 | 回复 | 文本对话 |
| `trait-model` | 入驻对话 + 长期语料 | TraitProfile | 性格与文风 |
| `memory` | 对话 + 事件 | MemoryItem | 记忆与承诺 |
| `actuator` | Intent ACT | 草稿 / 待办 / 日历 | 带确认门 |
| `registry` | manifest / presence | 在线表 | 设备与能力 |
| `api` | HTTP / WS | — | 鉴权后的 UI 数据与对话入口 |
| `audit` | 所有敏感操作 | audit_log | 审计 |

### 4.2 世界模型与信号注入接口（修复 C1 / M12）

StateVector：

```json
{
  "ts_ms": 1764800000000,
  "energy": 0.32,
  "social_battery": 0.18,
  "cognitive_load": 0.81,
  "affect": -0.2,
  "arousal": 0.3,
  "availability": "cautious",
  "confidence": 0.64,
  "evidence": ["evt_01J...", "evt_01J..."],
  "signals_used": ["sig_003", "sig_017"]
}
```

**效度声明（修复 B8）**：`energy / social_battery / cognitive_load / affect / arousal` 是**启发式代理指标，不是心理测量**。数字表型文献显示，手机被动传感与心理构念的相关性普遍偏弱（0.1–0.27）且不稳定。本设计不把它们当科学结论，只作为"是否适合开口"的粗判据，靠 Feedback 持续校准。任何界面文案不得把它们表述为医学或心理评估。

**FeatureRegistry（终态接口）**：

```python
class FeatureExtractor(Protocol):
    id: str
    version: str
    def extract(self, events: EventWindow) -> FeatureValue: ...

REGISTRY.register(BuiltinTimeOfDay())
REGISTRY.register(BuiltinBattery())
REGISTRY.register(DiscoveredSignal("sig_003"))   # 由发现回路动态注册
```

world-model 不硬编码信号清单，只遍历注册表。这是"不预设信号"在工程上的落点。

**脏数据处理（修复 v2.1-L6）**：attrs 值全是字符串，extractor 解析失败（非数值、越界、单位异常）时该特征本次置**缺失**，不参与 z-score 与融合，并计入 `parse_error` 指标；不猜测、不兜底为零。

### 4.3 信号发现：全自动加权（修复 C1）

用户选择**全自动**，所以设计重点从"确认交互"转到"护栏"。

**每日离线任务（cron）**：

输入：`events` 时间序列、`feedback`、`states` 变化点。输出：`signal_weights`。

四种互相独立的挖掘方法：

| 方法 | 目标 | 做法 |
|---|---|---|
| 单信号关联 | 哪个事件类型预示"接话" | `lift = P(REPLIED\|type 在窗口内) / P(REPLIED)`，Beta 先验平滑 |
| 组合信号 | 微小信号的组合 | 30 分钟窗口内做频繁项集（FP-growth），取 2–3 元组合的 top-K lift |
| 周期信号 | "每周三晚上"这类节律 | 对每个 type 的时间序列做自相关，周期与反馈时段对齐 |
| 前导信号 | 什么先于状态突变 | 变化点（CUSUM / 滑窗 z-score）前 N 分钟的 type 分布 vs 基线 |

**当前实现（2026-12-04）**：四种方法共用同一套候选签名与 holdout 闸。签名是事件类型列表，多类型表示“窗口内全部出现”；`@daily:<hour>` / `@weekly:<weekday>:<hour>` 表示周期相位，`@pre` 标记前导信号。组合用 FP-growth（30 分钟桶，2–3 元，桶支持 ≥3）；周期对按小时二值序列计算 lag=24/168/12 的自相关（阈值 0.25，相位按最近整点归并）；前导对状态 `availability/energy` 做滑窗 z-score（|z|≥1.8）找突变，比较突变前 10 分钟事件占比与基线（lift≥1.5）。单类型门槛 30 样本，模式类门槛 5 样本；holdout 仍要求 ≥5 次暴露且 lift>1。

**权重注入**：

```json
{
  "signal_id": "sig_017",
  "signature": ["sys.screen_off", "usage.app:douyin"],
  "target": "REPLIED",
  "weight": 0.12,
  "sample_count": 84,
  "status": "active"
}
```

**护栏（全自动的必要条件）**：

1. **置信度门槛**：样本数 < 30 不生效。
2. **权重上限**：单个发现信号 ≤ 0.2；所有发现信号合计 ≤ 0.4（不超过人工先验特征的总量）。防止一个奇怪信号突然主导判断。
3. **在线校准**：每次 Feedback 用 EMA 更新该信号权重；连续 5 次负反馈 → 权重归零并 `status=retired`。
4. **可回滚**：`signal_weights_history` 保留全部变更。
5. **全透明**：App 有只读的"她发现了什么"页，展示信号、权重、支撑样本数、生效时间。不是确认门，是透明窗。
6. **冷启动**：前两周只有人工先验特征；发现信号随样本量增长逐步接管。
7. **假发现闸（修复 v2.1-M1）**：候选先在训练窗通过，再在最近一周 holdout 数据上复现（lift 方向一致且样本达标）才注入；只过训练窗的留在 `signal_candidates` 不生效。Intent 每天 ≤ 6 次、REPLIED 稀疏，这是比权重上限更前置的防线。
8. **归因窗口（修复 v2.1-M1）**：在线校准只作用于生成该 Intent 时实际参与计算的信号（`states.signals_used`），不是当时所有活跃信号；窗口外信号不受该次反馈影响。

**"关键事件"的定义（修复 H2）**：`signal_weights` 中 `weight >= 0.15` 的活跃信号被触发时，即为关键事件，可触发 world-model 重算与 policy 评估。这个定义来自发现回路本身，不是硬编码清单——与"不预设信号"自洽。

### 4.4 处境引擎（修复 H2）

**Bootstrap（修复 H3）**：账户创建时立刻建 `sit_default`（默认处境），挂一份宽容策略。所有早期数据先归它。真实处境出现后，按下面的迁移规则转过去。

**特征与距离**：

- 所有特征先做 z-score 标准化（修复"量纲未定义"）。
- 距离用加权欧氏距离，时间桶与设备集合各有权重。
- **特征空间版本（修复 v2.1-M4）**：发现回路会动态注册/退役信号，特征维度随之变化。`situations` 落库 `feature_version`；版本不一致的样本与质心按**缺失维度掩码**计算距离与 EWMA 更新（缺失维度既不参与距离也不被更新），禁止跨版本直接比距。
- 阈值 `θ` 初始 0.5，用前两周数据的肘部法校准；用户可在设置里调"她把我的一天分得多细"。

**聚类与漂移**：

1. 每 5 分钟一个样本。
2. 距最近原型 < θ → 归入；否则新建处境 `sit_{n}`。
3. 归入时用 EWMA 更新质心（α = 0.05），避免质心漂移过快。
4. 连续 3 个样本距离 > 2θ，判为漂移，强制新建而不是硬塞。

**学习侧（原设计缺失）**：

```json
{
  "id": "sit_07",
  "centroid": {...},
  "label": null,
  "weight": 0.73,
  "sample_count": 412,
  "last_seen_ms": 1764800000000,
  "first_seen_ms": 1764000000000
}
```

- `weight = 0.9 * weight + 0.1 * feedback_score`（feedback_score ∈ [-1,1]）。
- 长期不出现的处境 `weight` 自然衰减。

**迁移语义（原设计缺失）**：

| 操作 | 规则 |
|---|---|
| 合并 A+B | 新质心 = 按 sample_count 加权平均；策略继承 weight 较大者；`intents.situation_id` 批量改指向新 id；feedback 保留 |
| 分裂 A → A1+A2 | 策略复制到两者，weight 各半，ignore_streak 清零，视为重新学习 |
| 用户删除 A | 策略删除；`intents.situation_id` 置 NULL 并标记 orphan；不删历史 |
| 用户改名 | 只改 `label`，不动任何数值 |

**命名权归用户**：系统只发现"这段时间高度相似"，不预设"这是通勤"。用户可以命名、合并、拆分、删除。

### 4.5 表达策略：冷启动先验 + 在线学习（修复 H1）

**数据字段（原设计缺失）**：

| 字段 | 含义 |
|---|---|
| `weight` | 该处境的主动性权重，0.05–1.0 |
| `silence_until_ms` | 静默截止时间 |
| `ignore_streak` | 连续忽略次数 |
| `channel_prior` | 通道偏好分布（JSON） |
| `tone_prior` | 语气偏好分布（JSON） |
| `explore_rate` | 探索率，默认 0.1 |
| `daily_count` | 当日已主动次数（持久化） |
| `eval_gate` | 评测回路自适应出的全局开口闸值，0.15–0.85，默认 0.30 |

**v1 规则 = 冷启动先验，不是终态**：

- 全局每日上限 6 次；每处境每日上限 2 次。计数以 `budget_ledger` 为唯一真源，`policies.daily_count` 只是当日缓存，重启后以 ledger 重算（修复 v2.1-M5）。
- "每日"按**账户时区**（`accounts.tz`，入驻时采集、用户可改）切日；跨时区旅行按账户时区，不随设备漂移（修复 v2.1-M5）。
- 连续忽略 3 次 → `weight *= 0.5`。
- `COMPLAINED` → `silence_until_ms = now + 24h`，`ignore_streak` 清零。
- 所有计数与截止时间**落库**，重启不清零（修复 M1）。
- 开口前先比较 `score < eval_gate`；闸下以 5% 概率探索一次，避免高闸值与低提案量互相锁定。
- `cautious` 状态下仍决定开口时，延后 10 分钟投递（`scheduled_at_ms`），避免在用户正忙时打断。
- `eval_gate` 由 `evaluation` 按增量样本调整：冷却 6 小时、每次至少 4 个新样本；低精度上调、低召回下调；24 小时无新样本时向默认值缓慢衰减。

**终态学习机制**：对 `(channel, tone)` 做 contextual bandit，v1 用 ε-greedy（ε=0.1）实现，接口抽象为 `StrategyUpdater`，后续可换 Thompson Sampling / UCB。

```python
REWARD = {REPLIED: +1.0, OPENED: +0.5, IGNORED: -0.2,
          DISMISSED: -0.6, COMPLAINED: -1.0}

weight = clamp(weight + α * (reward - weight), 0.05, 1.0)   # α = 0.1
channel_prior[ch] = normalize(channel_prior[ch] + α * reward)
```

**正反馈恢复（原设计缺失）**：只有降权没有升权会导致永久性消音。上面的 EMA 公式天然支持恢复——一次 `REPLIED` 就能把 weight 拉回来。

**"由轻到重"的正确表述（修复 L10）**：**单次表达序列内**只能逐级由轻到重，不能跨级突然加重；**跨序列的通道偏好可以被反馈修正**，不是永久棘轮。原 `escalation_level` 持久字段删除，改为序列内的临时状态。

### 4.6 设备仲裁（修复 L12）

```
score(device) = 0.35*capability_fit + 0.30*situation_fit
              + 0.20*response_rate + 0.15*presence
```

- 取 `argmax`；分差小于 0.05 时选侵入度更低的设备（wearable < phone < desktop/vehicle）。
- `capability_fit` = 必需能力命中比例；一个必需能力都未命中的设备直接出局。
- `presence`：在线 1.0；离线但 5 分钟内有心跳 0.4；否则出局。无设备过 0.35 阈值 → 不说话。
- 不向所有设备广播。
- **单设备阶段直接直通**；多设备时启用同一套评分，不另写分支。

### 4.7 对话与人格

- 第一阶段**只做文本**，走 `api` 模块的 HTTP + WebSocket。
- 模型经 OpenAI 兼容接口接入，可指向本地或云端。
- 入驻对话产出三样东西并落库：`trait_profiles`、`preference_seeds`、初始 `memories`。

**"主动开口"的定义（修复 L8）**：指**未被邀请的主动发起**（unsolicited）。入驻对话中的提问是对话内轮次，不算主动开口；因此"第一天不主动开口"与"第一天会问你 3–5 个问题"不矛盾。

### 4.8 记忆与遗忘（修复 H13）

**权威库在服务端**（开发期是本机 PC，上线后是云）。手机只缓存 24 小时事件，不存长期记忆。

**"卸载即焚"文案删除（ADR A4）**。替换为三层语义：

| 场景 | 行为 |
|---|---|
| 卸载 App | 端侧缓冲、凭据、本地缓存删除；服务端数据保留 |
| 用户删除单条记忆 | 该记忆 + 其 embedding 删除；来源事件标记 `redacted` |
| 账户注销 | **全量物理删除**（30 天冷静期后硬删），包括 events / states / situations / policies / memories / conversations / signal_weights |

**运行期 append-only 与遗忘的冲突（修复）**：

- 运行期 events 只增不改，保证可追溯。
- 遗忘流程使用 **tombstone + 后台 purge**：先写 `deleted_at`，再由 purge job 做物理删除，并触发 `states.evidence` 重算、`situations` 标记待重聚类。
- `audit_log` 记录"谁在什么时候删了什么类别"，但不保留被删内容本身。

**App 端入口**：App 只保留「对话 / 设置」两页；记忆的查看与删除仍通过 `GET/DELETE /api/v1/memory`（用户会话）完成，设置页只保留连接、通知、无障碍与高权限、解除配对。

**记忆写入**：用户显式说“记住 / 记一下 / 帮我记 / 提醒我”时，对话模块落一条 `memories`（同句去重），并在 `audit_log` 记录 `memory.create`；不依赖 LLM 是否可用。

**承诺与提醒**：`提醒我` 先落 `commitments`（单一执行态），`memories.kind='commitment'` 只存 `commitment_id` 引用。时间解析支持“N 分钟后 / N 小时后 / 今天/明天/后天 + 上午/下午/晚上 + N 点 / HH:MM”；解析不出则保留承诺但不定时提醒。到期由心智每分钟检查，成功下发 `提醒你：…` Intent 后才标记 `notified_at_ms`，离线不丢也不重复；用户在通知上点“记下了”或回复（OPENED/REPLIED）会把对应承诺置为 `done`。

**LLM 抽取（可选）**：配置 `MIND_LLM_BASE_URL` 且 `MIND_LLM_MEMORY_EXTRACT=1` 时，每轮用户消息后台调用一次抽取，最多 3 条；模型同时给出 `kind=fact|preference`、`layer=short|long`、`importance=0~1`、`confidence=0~1`。严格限制长度、去重、忽略凭据/诊断/一次性情绪，失败不影响对话。抽取前写 `audit_log` 的 `llm.egress(memory_extract)`。

**双记忆系统（短期 / 长期）与遗忘曲线**：

| 项 | 设计 |
|---|---|
| 分层 | `memories.layer = short \| long`；显式“记住”、入驻问卷、画像、手机备份聚合事实落 `long`；对话中模型判断只在近期有用的事实落 `short` |
| 衰减 | 艾宾浩斯保留率 `R = exp(-Δt / S)`，`S` 为稳定度（天）。短期初始 `S=0.75~3`；长期按类别（fact 90 / preference 150 / commitment 180 / profile 365）再乘重要性。`Δt` 优先按“活跃天”计算，休假不制造遗忘 |
| 检索 | 混合检索：`0.7×向量相似度 + 0.3×关键词重合`，再乘 `(0.35 + 0.65R) × (0.75 + 0.5×importance) × 置信度 × 证据数`；关键词走 SQLite FTS5(trigram) + LIKE 兜底；短期 `R≤0.02` 被抑制 |
| 关联 | 写入时与余弦 ≥0.62 的旧记忆建立 `memory_links`；检索取 Top 结果后做 1 跳扩散，补足“低相似度但相关”的召回 |
| 使用强化 | 每次被检索命中：`S = min(1.4S + 0.25, 3650)`、`access_count+1`、刷新 `last_access_ms` 与活跃天；休眠记忆被命中后自动唤醒 |
| 冲突更新 | 长期事实写入前，用相似候选 + LLM 判断 `duplicate / update / conflict / independent`；重复则复用旧记忆，更新/矛盾则给旧记忆写 `valid_to_ms` 与 `superseded_by`，历史保留但不再进入当前上下文 |
| 睡眠巩固 | 每日一次：先把 ≥3 条相关短期记忆用 LLM 压成 1 条长期摘要；再合并近似重复、晋升 `importance≥0.8` 或 `access_count≥2` 的短期记忆；最后软删除低保留率短期记忆 |
| 休眠与遗忘 | 短期 `R≤0.02` tombstone，24 小时后物理删除；长期 `R≤0.05` 进入 `dormant_at_ms` 休眠，不删除，相关检索可复活 |
| 工作记忆 | 对话超过 40 条后，把较早消息滚动压缩为 `conversation_summaries`；上下文只带“摘要 + 最近 12 条原文” |
| 展示 | 记忆接口返回 `layer / importance / confidence / evidence_count / retention / access_count`；App 不再展示记忆页，保持对话与设置两页 |

**向量检索**：`memories.embedding` 存 float32 向量；优先用 OpenAI 兼容 `/embeddings`，失败或未配置时退回本地哈希词袋向量（中文字符 bigram）。启动时对缺失向量做限量回填，并补齐 FTS 索引与历史记录的有效期字段。

**events 保留期**：默认 180 天，可配置；到期归档或删除。

**备份与遗忘（修复 v2.1-M3）**：每日加密备份不在遗忘路径上逐条清除；备份保留期 ≤ 35 天，轮换后数据才真正不可恢复。因此注销的完整承诺是"**30 天冷静期 + 备份轮换（≤35 天）后完全不可恢复**"，面向用户的文案必须按此写，不承诺即时物理删除。

**commitments 单一事实源（修复 H4）**：`commitments` 表是唯一执行态来源；`memories.kind='commitment'` 只存叙述引用（`commitment_id`），不重复存状态。

### 4.9 执行工具箱（修复 M5）

| 工具 | 是否需要确认 | 说明 |
|---|---|---|
| `calendar.read` | 否 | 结果不得自动进入对外草稿 |
| `draft.message` | 否（本身即草稿） | 一键发送前必须用户确认 |
| `draft.report` | 否（草稿） | 同上 |
| `todo.create` | 是 | 写入即产生副作用 |
| `calendar.write` | 是 | 明确属于对外副作用，同样草稿 + 确认 |
| `remind.schedule` | 是 | 同上 |

**ACT 草稿确认流（当前实现）**：
1. 心智只生成 `Intent.kind=ACT` 草稿，携带 `action`（白名单）与 `action_json`，不执行副作用。
2. 设备通知显示“她起草了一个待办”，提供「确认执行」与「先不用」；通知被划掉后仍可通过 `GET /api/v1/drafts` 与确认接口处理。草稿投递到通知后**仍保持 `pending`**（只记录 `sent_at`），否则确认入口会失效；`retry_count` 标记已投递，避免每个 outbox tick 重复推送。
3. 用户点确认后，App 用**用户会话**调用 `POST /api/v1/drafts/confirm`，带上 `intent_id`；服务端以保存的草稿参数为准，防止客户端篡改。`commitment.create` / `todo.create` / `remind.schedule` 均落到承诺执行态，并回写一条 `kind='commitment'` 的记忆引用；成功后草稿置 `acked`。
4. 取消调用 `POST /api/v1/drafts/{id}/cancel`，置 `cancelled`；过期草稿不再出现在列表，确认返回 404。设备凭据不能确认或取消草稿。
5. **设备操作（`ui.*`）**：`ui.open_app / ui.tap_text / ui.input_text / ui.swipe / ui.global / ui.read_screen` 与承诺类动作共用草稿与确认链路。服务端做白名单与参数校验（确认接口返回 `execute`），设备端由无障碍服务执行；通知栏确认时先收起 shade 再操作。支付/银行/钱包类应用与密码框默认拦截，屏幕文字仅在用户主动开启「读取屏幕文字」后上报，且不回读本 App 自身界面。

**注入防护（修复 M5）**：通知正文、`Feedback.note` 等不可信内容进入 LLM 上下文前，统一用 `<untrusted>` 包裹并加 spotlight 声明；工具调用走白名单 + 参数校验；`calendar.read` 的结果标记为 `sensitive`，不得自动拼进对外草稿。

### 4.10 四个回路的关系

| 回路 | 输入 | 机制 | 输出 | 护栏 |
|---|---|---|---|---|
| 信号发现 | events, feedback | 关联/组合/周期/前导 | signal_weights | 样本门槛、权重上限、退役、可回滚 |
| 处境识别 | StateVector 序列 | 标准化聚类 + 漂移检测 | situations + weight | 用户可命名/合并/删除、迁移语义 |
| 表达策略 | feedback | ε-greedy bandit + EMA | policies | 预算、静默、正反馈恢复 |
| 开口评测 | policy_decisions, feedback, messages | CD/FA/MN/NR 四象限 + 增量台账 | evaluation_runs、eval_gate | 投递感知 FA、增量消费、冷却/衰减、闸下探索、可回滚 |

`feedback` 是前三个回路的标签源，由 `learning` 统一消费；`evaluation` 只做第二消费者。为避免双重调整，**`policies.weight` 只由 `learning` 写，`eval_gate` 只由 `evaluation` 写**。评测口径是代理标签，不是人工标注；NR 会随静默时长累积，读数应优先看 Precision / Recall。

---

## 5. 身体：Android 参考实现

### 5.1 模块

```
app/
├── core/        # DI、配置、设备身份、Keystore
├── probe/       # 探针契约与注册表
│   ├── SensorProbe         # id/description/capabilities/batterySensitive/requiredPermissions
│   ├── ProbeManager        # 注册、启停、配置、电量策略、状态、Manifest 能力清单
│   └── probes/             # UsageProbe / ScreenProbe / EnvProbe / MotionProbe / NotificationProbe / AudioProbe
├── sensors/     # 系统绑定适配器
│   ├── CompanionNotificationListener  # 只把通知转交 NotificationProbe
│   └── ActivityReceiver                # 只把活动识别转交 MotionProbe
├── pipeline/    # 事件化、去重、聚合、采样
├── buffer/      # Room 持久化环形缓冲（落盘，修复 L11）
├── port/        # MQTT 客户端、离线队列、重连、时钟校正
├── executor/    # 意图执行：Speech / Notify / Haptic / Widget
├── ui/          # Compose：对话、记忆、发现、设置
└── service/     # 前台服务
```

### 5.2 权限与合规（修复 M10，逐条核对官方文档）

| 权限 | 获取方式 | 事实与限制 |
|---|---|---|
| `PACKAGE_USAGE_STATS` | 设置里的**特殊访问**，非运行时弹窗 | 需引导用户手动开启；数据有粒度与延迟，Doze 下可能推迟 |
| 通知使用权 | 设置里的**特殊访问** | 需要本地读取 `Notification.extras`（EXTRA_PEOPLE / MessagingStyle）来解析发送者；**"不上传正文"不等于"不读正文"**，文档与 UI 文案都要说清楚 |
| `RECORD_AUDIO` | 运行时授权 | Android 14+ 必须声明 `foregroundServiceType="microphone"` + `FOREGROUND_SERVICE_MICROPHONE`；必须展示常驻通知 |
| `ACTIVITY_RECOGNITION` | 运行时授权 | Android 10+ 需要；**`ActivityRecognitionApi` 已废弃**，改用 `ActivityRecognition.getClient()` |
| 精确闹钟 | 特殊访问 | **默认不用**。Android 14 起新装应用默认拒绝；`USE_EXACT_ALARM` 受 Play 受限权限政策约束，本产品大概率不符合资格。默认用 WorkManager + `setAndAllowWhileIdle`（非精确），仅在用户明确要求且 `canScheduleExactAlarms()` 为真时升级 |
| 电池优化白名单 | 特殊访问 | 只豁免 Doze 部分限制，**不豁免 App Standby Buckets，也挡不住 OEM 杀后台**；不得宣称"开启后常驻" |

**探针级策略**：低于 `battery_floor_pct` 且未充电时，只暂停 `batterySensitive` 探针（usage/motion/audio），屏幕与环境继续；电量恢复或充电后自动重启。电量监听由 `ProbeManager` 自己持有，不依赖 EnvProbe 是否被关闭。远端只能改 `enabled/interval_ms/battery_floor_pct`，不能开启麦克风。

### 5.3 端侧预处理职责

端侧负责：原始信号 → 事件、采样节流、落盘缓冲（SQLite，容量上限 24h，按 ts 淘汰）、压缩批量。

端侧不负责：判断该不该开口、生成内容、长期记忆。

**缓冲落盘（修复 L11）**：用 Room/SQLite 而非内存，`msg_id` 持久化，进程被杀后重启可续传。

### 5.4 表达的**五**种形式（修复 L1）

| 意图 | 手机上 |
|---|---|
| `SPEAK` | 系统 TTS（TTS 选型见未决项，先兜底） |
| `NOTIFY` | 轻通知，文案由心智决定 |
| `ASK` | 通知内联回复 / App 浮层 |
| `ACT` | 草稿卡片 + 一键确认 |
| `HINT` | 小组件角标 / 极轻提示 |

### 5.5 离线行为（ADR A5）

不做本地兜底，明确行为：

| 心智不可达时 | 行为 |
|---|---|
| 事件采集 | 继续，落盘缓存，重连后回补 |
| 缓存的 Intent | 检查 `expires_at_ms`，过期丢弃；未过期也不执行（避免脱离情境的陈旧表达） |
| 对话 | 显示离线态，不假装能回 |
| 提醒 / 承诺 | 不本地触发（这是已知取舍） |
| 可用性 | 依赖网络；列入风险表 |

---

## 6. 数据模型

SQLite（WAL），按多租户预留 `account_id`；类型使用可移植 SQL 子集，迁移到 PostgreSQL 时做类型映射（`TEXT`→`JSONB`、`BLOB`→`bytea`），**不宣称"完全兼容 PG"**（修复 L13）。Python 侧用 `aiosqlite`，不用阻塞版 `sqlite3`。

| 表 | 关键字段 |
|---|---|
| `accounts` | id, created_at, deleted_at, status, **tz**（账户时区，预算切日用，修复 v2.1-M5） |
| `devices` | id, account_id, form_factor, fw, last_seen（派生缓存） |
| `device_credentials` | device_id, credential_hash, issued_at, revoked_at |
| `pairing_sessions` | token, account_id, created_at, expires_at, confirmed, **user_token_plain**（确认后待下发的一次性用户会话） |
| `capabilities` | device_id, capability, meta_json |
| `presence` | device_id, state, updated_at |
| `events` | id, account_id, device_id, ts_ms, type, attrs_json, confidence, deleted_at |
| `event_catalog` | type, first_seen, count, stats_json |
| `dedupe` | msg_id PK, first_seen_ms, expire_ms |
| `states` | id, account_id, ts_ms, vector_json, evidence_json |
| `situations` | **PK(account_id, id)**, id, account_id, centroid_json, label, **weight, sample_count, last_seen_ms**, first_seen_ms |
| `policies` | **PK(account_id, situation_id)**, situation_id, **weight, silence_until_ms, ignore_streak, channel_prior, tone_prior, explore_rate**, daily_count（当日缓存，真源在 budget_ledger，修复 v2.1-M5）, updated_at |
| `budget_ledger` | account_id, date, situation_id, count |
| `intents` | id, account_id, situation_id, **state_id**, device_id, kind, text, **tone**, priority, **expires_at_ms**, **dedupe_key**, evidence_json, status, **action, action_json**（ACT 草稿参数） |
| `feedback` | id, **account_id**, intent_id, device_id, reaction, latency_ms, note, **ts_ms**（修复 v2.1-H4：学习回路按时间归因需要） |
| `signal_candidates` | id, account_id, signature_json, target, support, lift, status |
| `signal_weights` | id, account_id, signal_id, weight, sample_count, status, updated_at |
| `signal_weights_history` | id, signal_id, old_weight, new_weight, reason, ts |
| `trait_profiles` | account_id, persona_json, style_json, updated_at |
| `preference_seeds` | account_id, key, value, source, created_at |
| `memories` | id, account_id, kind, content, **embedding BLOB（float32 向量）**, source_ids_json, commitment_id, deleted_at |
| `commitments` | id, account_id, due_at, content, status, **source, notified_at_ms, intent_id**（提醒单一执行态） |
| `conversations` / `messages` | id, account_id, role, content, ts |
| `event_payload_cache` | id, account_id, ciphertext, expires_at（通知正文临时短存，见 8.3） |
| `audit_log` | id, account_id, actor, action, target_kind, ts |
| `user_sessions` | id, account_id, token_hash, created_at_ms, expires_at_ms, revoked_at_ms, source（配对确认后签发给 App 的短期用户会话） |
| `policy_decisions` | id, account_id, ts_ms, situation_id, state_id, device_id, proposed, reason, score, availability, intent_id, **policy_version, gate, weight**（决策时的策略版本与闸值/权重快照） |
| `evaluation_runs` | id, account_id, ts_ms, window_days, episodes, **cd/fa/mn/nr**, precision/recall/f1/accuracy/false_alarm_rate, gate_before/after, **policy_version, delta_cd/fa/mn/nr**, details_json；保留 180 天 |
| `evaluation_consumed` | decision_id PK, account_id, decision_ts_ms, evaluated_at_ms, quadrant（增量消费台账，每条决策只计一次） |
| `evaluation_state` | account_id PK, policy_version, **累计 cd/fa/mn/nr/unseen**, last_decision_ts_ms, last_gate_adjust_ms（单一闸值更新器状态） |
| `kv` | `eval_gate:<account>`、`eval_last_ms:<account>` 等评测运行状态 |

索引：`events(account_id, ts_ms)`、`events(account_id, type)`、`states(account_id, ts_ms)`、`intents(status)`、`signal_weights(status)`（修复 v2.1-H4：type 索引加账户前缀，避免多租户跨账户扫）。

向量检索：万条以内用 SQLite BLOB + numpy 暴力余弦，够用（约 30MB、毫秒级），不引入向量库。

---

## 7. 关键流程

### 7.1 设备配对（修复 H10）

```
用户在 PC/App 登录账户（用户认证见 8.1，修复 v2.1-H3）
  → PC/云端生成 pairing_session：一次性 token（5 分钟有效，服务端只存哈希，修复 v2.1-M7）+ 二维码
  → App 扫码，提交 device_id + 公钥摘要 + token
  → registry 生成"待确认"记录
  → 用户在已登录会话中点确认
  → 服务端签发 device_credential（短期客户端证书，绑定 device_id，默认 30 天，到期前静默轮换，修复 v2.1-M7）
  → App 存 Keystore / EncryptedSharedPreferences
  → MQTT 连接（ACL 只允许自己的主题）
```

**没有用户确认这一步，局域网内任何设备都能自报身份进账户。** 这是 v1 必须有的。

### 7.2 事件上行

```
sensors 采集 → pipeline 事件化 → buffer 落盘 → port 批量
  → MQTT(up) → ingest 校验/去重 → events 落库
  → 判定实时 or 回补（3.8）
  → 实时：world-model 增量 → states
  → 回补：只补 events/states 历史段 + 聚类统计
```

### 7.3 一次主动开口

```
policy 评估（5 分钟定时 + 关键事件触发）
  → 预算检查（持久化计数）
  → 生成 Intent（含 expires_at_ms / state_id / evidence）
  → routing 选设备（单设备直通）
  → outbox 下发（MQTT Message Expiry Interval）
  → executor 执行
  → 用户反应 → Feedback → learning 更新三处权重
```

### 7.4 反馈闭环

```
COMPLAINED → silence_until = now+24h，weight*=0.5，设备 response_rate 下降
反复同类拒绝 → 触发情境重聚类（可能不是时机错，是处境划错了）
```

### 7.5 账户注销

```
用户确认注销 → 账户进入 30 天冷静期（软删除，所有接口拒绝访问）
  → 到期 → purge job 全量物理删除
  → audit_log 留一条"账户已删除"，不含内容
```

账户注销通过 `POST /api/v1/account/delete`（需用户会话）完成；App 设置页只保留解除配对，不展示注销入口。

---

## 8. 安全与隐私

按**云端目标环境**设计（ADR A8），不是局域网玩具。

### 8.1 身份与授权

| 项 | 设计 |
|---|---|
| 用户认证 | 账户注册/登录：passkey 或邮箱 + OTP；会话用短期 Bearer token + 刷新令牌；配对确认、记忆删除、账户注销等敏感操作必须已认证会话（修复 v2.1-H3） |
| 设备配对 | 一次性 token（服务端只存哈希）+ 用户确认（7.1） |
| 凭据签发 | 短期客户端证书（mTLS），绑定 device_id，默认 30 天、到期前静默轮换；可单独吊销，吊销即踢除在线连接并清除 retained presence（修复 v2.1-M7 / v2.1-L3） |
| MQTT ACL | 每凭据只能 pub/sub `v1/{account}/{device}/#`，**禁止 `v1/#` 通配订阅** |
| HTTP / WS | 配对确认后，App 同时获得设备凭据（端口/MQTT）与短期用户会话（默认 7 天）；用户会话可执行记忆删除、处境命名等敏感操作；WS 连接鉴权 + 空闲超时 |
| 凭据存放 | Android Keystore / EncryptedSharedPreferences |
| 开发期用户令牌 | **无默认值**；服务启动时随机生成并写入 `data/dev_token`（0600），每次启动轮换；CLI 只读该文件，不触发轮换；生产必须改用正式用户认证 |

### 8.2 传输与静态存储

- 全程 TLS 1.3；云上用正规证书，开发期用自签 + 仅 debug 构建的 `network-security-config`。
- 不保留明文回退：1883 关闭，只开 8883。
- 静态加密**默认开启**（SQLCipher 或云盘加密），不留"可选"。
- `./data` 权限 700；日志脱敏（不写事件值、不写对话原文）。

### 8.3 数据出机边界（修复 M2 / M3）

**字段级白名单**——只有这些可以发给 LLM：

| 可出机 | 禁止出机 |
|---|---|
| 用户当前消息 | 原始事件流 |
| TraitProfile（脱敏后） | states 向量 |
| 摘要后的记忆片段 | 通知正文 |
| 用户显式触发的片段 | 设备标识、SSID |

- 记忆摘要在服务端本地完成（模板 / 抽取式规则，不经 LLM）；若未来改用 LLM 摘要，该调用本身计为一次 egress，走同一同意与审计流程（修复 v2.1-M2）。
- 切换云端 LLM 必须**显式告知 + 用户同意**。
- 每次 egress 记 `audit_log`。
- **通知正文例外路径**（M3）：用户主动触发代拟回复时，协议层要求 consent token + 片段 ≤ 4KB + TTL ≤ 24h；内容进 `event_payload_cache`（加密、到期即删），**不进 events / memories**。

### 8.4 哈希与最小化（修复 M7）

`sender_hmac` / `ssid_hmac` 一律用**每账户密钥的 HMAC-SHA256**，禁止无盐哈希。密钥存在服务端安全区 / Android Keystore。能不用发送者标识就不用的地方，优先最小化。

### 8.5 上行防护（修复 M6）

| 防护 | 规则 |
|---|---|
| 速率 | 每设备每秒 ≤ 20 条消息，超出丢弃并告警 |
| 大小 | 单消息 ≤ 64KB，解压后 ≤ 1MB |
| 解压炸弹 | 解压前检查压缩比上限 |
| attrs | 键值长度 ≤ 1KB，禁二进制 blob，类型校验 |
| Feedback | 校验 `intent_id` 属于**该账户**（跨设备反馈合法：ASK 推到手机、平板回复是正常场景，设备维度只记录不拒绝，修复 v2.1-H6）；异常反馈（频繁 COMPLAINED）触发风控 |

### 8.6 审计必记清单

凭据签发/吊销、配置变更、通知正文读取、LLM egress、记忆删除、账户注销、预算绕过尝试。`audit_log` 只记动作与类别，不记内容。每行追加**哈希链**（含前行哈希），防事后篡改（修复 v2.1-L5）。

### 8.7 红线（架构级，不是注释级）

1. 不做跨用户训练。
2. 不上传常驻录音。
3. 设备不直连 LLM（网络策略 + egress 白名单双重保证）。
4. 不做原始数据共享。

---

## 9. 部署

### 9.1 开发期（本机）

```
deploy/docker-compose.dev.yml
├── mosquitto    :8883(TLS) 或 :1883(仅 127.0.0.1，仅供假设备)
├── mind         :8000  (绑 127.0.0.1)
├── ollama       :11434 (绑 127.0.0.1，可选)
└── ./data       SQLite、日志
```

- Android 模拟器访问宿主机用 **`10.0.2.2`**，所以 mind 与 mosquitto 保留 127.0.0.1 绑定即可（10.0.2.2 映射到宿主 loopback）。
- 真机联调时才需要绑 `0.0.0.0` + 局域网 TLS，开发期不必。

### 9.2 上线（云端）

| 组件 | 做法 |
|---|---|
| 计算 | 单实例容器起步，无状态，可水平扩 |
| 存储 | 托管 PostgreSQL + 对象存储（音频/大文件，如有） |
| MQTT | 托管 broker 或自建 mosquitto 集群，必须 TLS + ACL |
| 入口 | 反向代理终止 TLS，HTTP/WS 走同一域名 |
| 密钥 | 云 KMS / Secrets Manager，不落镜像 |
| 备份 | 数据库每日加密备份，跨可用区；**单盘故障列入风险表** |

### 9.3 恢复流程（修复 M1）

**`intents.status` 状态机（修复 v2.1-M6）**：`pending → sent → acked | expired | failed`。`pending` 可下发；`sent` 未确认可重试，重试上限 3 次，超限转 `failed`；`acked / expired / failed` 为终态，不可复活。**例外**：`ACT` 草稿不进入 `sent`，投递后仍为 `pending`，只能经用户确认（`acked`）、取消（`cancelled`）或 24h 过期（`expired`）进入终态。

- 启动时：从 `states` 重建滑动窗口；把 `pending` 与未超上限的 `sent` 重新入 outbox；`dedupe` 表提供幂等兜底。
- 预算计数、静默截止全部从 `budget_ledger` / `policies` 恢复，**重启不清零**。

---

## 10. 开发与验证环境（Android 模拟器）

本机有 Android 模拟器，开发期在其中验证。模拟器能验什么、不能验什么必须写清楚，避免误判。

### 10.1 模拟器可验证

| 项 | 做法 |
|---|---|
| MQTT 连通 | 模拟器内连 `10.0.2.2:8883`（或开发期 1883） |
| 通知监听 | `adb shell cmd notification allow_listener <pkg>/<service>` |
| 使用情况访问 | `adb shell appops set <pkg> GET_USAGE_STATS allow` |
| 前台服务 + 麦克风类型 | 需用带 Google APIs 的系统镜像；麦克风取宿主输入 |
| 传感器 | 模拟器支持虚拟加速度计、光线；用 Extended Controls 注入 |
| Doze | `adb shell dumpsys deviceidle force-idle` / `unforce` |
| 进程被杀 | `adb shell am kill <pkg>`，验证缓冲落盘与重连 |
| 时钟偏移 | 改模拟器系统时间，验证 `TimeSync` 校正 |

### 10.2 模拟器不能验证（必须列进风险）

- OEM 杀后台策略（国产 ROM 的现实行为）。
- 真实移动网络切换、弱网、Wi-Fi 与蜂窝交替。
- 长周期节律（模拟器时间可以加速，但样本不代表真实生活）。
- 真实噪声环境下的 VAD 准确率。
- 真实功耗。

**结论**：模拟器用于功能与协议验证；行为验证（常驻、耗电、后台存活）必须留到真机。

---

## 11. 工程结构

```
virtual-companion/
├── proto/port/v1/          # 协议唯一真源，两侧代码生成
├── mind/
│   ├── app/
│   │   ├── ingest/
│   │   ├── learning/
│   │   ├── feature_discovery/
│   │   ├── world_model/
│   │   ├── situation/
│   │   ├── policy/
│   │   ├── routing/
│   │   ├── outbox/
│   │   ├── dialogue/
│   │   ├── trait_model/
│   │   ├── memory/
│   │   ├── actuator/
│   │   ├── registry/
│   │   ├── evaluation/          # 主动开口评测与闸值更新
│   │   ├── api/
│   │   └── audit/
│   ├── migrations/
│   └── tests/
├── android/
│   └── app/src/main/java/com/vc/companion/
│       ├── probe/               # 探针契约、注册表、各探针
│       ├── sensors/             # 系统监听器适配器
│       ├── pipeline/            # 事件化与落盘
│       ├── port/                # MQTT 端口
│       ├── executor/            # 意图执行
│       ├── ui/                  # Compose
│       └── service/             # 前台服务
├── tools/
│   ├── fake_device.py      # 协议联调
│   └── replay.py           # 事件回放（含回补语义）
├── deploy/
└── docs/
```

模块表、架构图、目录树三者必须一致；新增模块三处同步改。

---

## 12. 施工顺序（依赖序）

| 阶段 | 内容 | 完成标志 |
|---|---|---|
| 1 | 协议 v1 + 假设备 + MQTT + presence 状态机 | 手工注入一条 Downstream 可达假设备 |
| 2 | ingest + dedupe + events + event_catalog + 时钟校正 + 迟到双路径 | 断网回补不触发表达 |
| 3 | world-model + FeatureRegistry + states | 产出带 evidence 的状态 |
| 4 | situation-engine（含 sit_default 与迁移语义） | 两周数据能长出可命名的处境 |
| 5 | policy + routing + 预算（持久化） | 假设备收到"该说话了"，重启不重置预算 |
| 6 | learning + feedback 闭环 + evaluation 评测回路 | 忽略/接话能改变策略与处境权重；评测按增量样本调闸且可回滚 |
| 7 | feature-discovery（需 ≥2 周数据） | 在注入已知信号的合成数据上复现该信号，且能回滚（修复 v2.1-L4） |
| 8 | Android 采集 + 执行（模拟器验证） | 真机/模拟器跑通上下行 |
| 9 | 入驻对话 + trait-model + preference_seeds | 冷启动产出画像并落库 |
| 10 | memory + 遗忘/注销流程 | 记忆可查可删，注销可全量清除 |
| 11 | actuator（全部带确认门） | 草稿类任务可用 |
| 12 | 第二设备 + 仲裁 | 不广播，能选对设备 |

**关键修正（修复 H3）**：situation-engine 从原第 8 移到第 4，policy 与 feedback 才有处境可挂；`trait_profiles` / `preference_seeds` / `memories` 的产出不早于其存储模块。

前 7 步不需要手机，用 `fake_device.py` 完成。协议与心智先于身体，这是刻意的。

---

## 13. 可观测性与指标

审计指出北极星指标无机制。这里落地。

| 指标 | 定义 | 采集方式 |
|---|---|---|
| 接话率 | REPLIED+OPENED / 全部 Intent | `feedback` 聚合 |
| 打扰率 | COMPLAINED+DISMISSED / 全部 Intent | `feedback` 聚合 |
| 预测提前量 | 状态突变前 N 分钟已有 Intent 的比例 | policy 生成**定时 Intent**：提前生成、到点下发 |
| 魔法时刻 | 用户说出"你怎么知道"的周频次 | 对话文本规则检测 + 用户点开后的追问计数 |
| 开口四象限 | CD / FA / MN / NR，以及 unseen（无投递证据的过期提案） | `evaluation_runs` + `evaluation_consumed` 增量台账 |
| 开口质量 | Precision、Recall、F1、Accuracy、False-Alarm Rate | 每次评测快照；NR 会累积，读数优先看 P/R |
| 闸值曲线 | `gate_before → gate_after` 与 `gate_reason`（low_precision/low_recall/dead_band/stale_decay/cooldown） | `evaluation_runs` 与 `audit_log` 的 `eval.gate_adjust` |

**预测提前量的机制（已实现）**：`policy` 在 `cautious` 状态下仍决定开口时，不立即投递，而是把 Intent 的 `scheduled_at_ms` 设为 10 分钟后，outbox 到点再发；TTL 从计划投递时刻起算。`/api/v1/metrics` 返回最近 7 天“状态突变前 10 分钟是否已有决策”的比例，以及 `scheduled_at - created_at` 的平均决策提前量。

**可观测性**：

- 结构化日志：`ingest` / `policy` / `outbox` 三段必带 `intent_id`，可串起一次开口的全链路。
- 指标：MQTT 连接数、事件速率、Intent 生成/丢弃比、预算消耗、反馈分布。
- `audit_log` 是合规视图，不是埋点。

---

## 14. 风险与未决项

### 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 端侧事件抽象做薄 | 上层判断失效 | 特征下沉到端侧，SDK 要厚 |
| 全自动加权学偏 | 判断变得不可控 | 权重上限、样本门槛、连续负反馈退役、可回滚、透明页 |
| 处境聚类漂移 | 策略错位 | 用户可命名/合并/删除 + 迁移语义 |
| 心理构念效度有限 | 判断不准被当真 | 明确代理指标定位，文案不越界，靠 feedback 校准 |
| 模拟器无法验证 OEM 杀后台 | 上线后存活率未知 | 真机验证列为上线前置条件 |
| 精确闹钟 Play 资格 | 定时不可靠 | 默认非精确方案，不承诺精确 |
| 单实例故障 | 服务中断 | 无状态 + 托管存储 + 备份 |
| 无障碍推迟 | ACT 能力受限 | 先草稿，后自动化 |
| 语音未做 | 通话场景缺失 | 第一阶段文本，语音待选型 |

### 未决项

- 人格预设方案（温柔 / 毒舌 / 克制）——接口已留 `tone`。
- 产品名。
- TTS 选型（第一阶段用系统 TTS 兜底）。
- 端侧 VAD 模型：**默认倾向 Silero**（MIT，v4≈1.7MB，ROC-AUC≈0.91，噪声集显著优于 WebRTC），WebRTC VAD 仅作超轻量降级备选（BSD-3，数百 KB，ROC-AUC≈0.73）。二者不是对等的二选一。
- 是否引入无障碍自动化。
- 云端 LLM 供应商与成本模型。

---

## 15. 一句话总结

**一个心智、一套协议、无限身体；三个回路必须真闭环，否则"不预设"只是口号。**

所有取舍服从两条：任何会把她变成"两个人"的方案不采用；任何会把设备或心智绑死的方案不采用。全自动学习是用户的选择，代价是护栏必须比人工确认更硬。
