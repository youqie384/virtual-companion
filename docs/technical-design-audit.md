# 虚拟伙伴智能体 · 技术设计文档审计报告

| 项 | 内容 |
|---|---|
| 审计对象 | `docs/technical-design.md`（v1.0，2026-12-04，状态"设计定稿，待施工"，721 行） |
| 参照文件 | `brainstorming-transcript.md`（62 行，产品头脑风暴转录） |
| 审计日期 | 2026-12-04 |
| 审计方式 | 全文通读 + 三视角并行评审（架构 / 安全隐私 / 事实与一致性），全部发现逐条对照原文行号交叉核实；外部事实对照 MQTT 5 规范、Protobuf 官方文档、Android 官方文档与数字表型文献 |
| 发现统计 | **1 CRITICAL · 14 HIGH · 12 MEDIUM · 13 LOW**（去重合并后） |
| 威胁模型校准 | v1 单用户、心智服务部署于用户自家 PC（局域网）+ Android App；迁云后恶化项已单独标注 |

---

## 0. 执行摘要

这份文档的**骨架是优秀的**：心智/身体彻底分离、接入端口作为唯一耦合面、"只上报事件不上报原始数据 / 只下发意图不下发形式 / 接入先报能力"三原则自洽且互相强化、proto 唯一真源 + 假设备先行的联调路径是成熟的工程判断、"沉默是合法输出"与反打扰预算作为不可绕过的系统级约束准确抓住了产品命脉，部署选型克制、贴合单用户规模。

**但文档自称的核心——三个学习回路——大部分没有被设计出来**：

- "信号发现"只有存储与登记，没有任何发现机制（CRITICAL）；
- "表达策略学习"实为硬编码规则表，与第 0 节"不预设表达方式"的技术约束自相矛盾；
- "处境聚类"的反馈侧空心，权重无载体、重聚类无迁移语义。

数据模型、模块边界与施工顺序均未围绕这三个回路闭合，**"终态架构、不分版本"的声称因此不成立**。协议层另有多处"可施工但错误"的细节（gzip 标志循环依赖、ttl 无执行点、迟到数据无路径、presence 状态机不完整、时钟基准无机制），说明设计尚未做过端到端消息流推演。安全层在"身份与授权"和"遗忘语义"两处存在系统性缺口，核心隐私承诺（可遗忘、卸载即焚）在架构上无法兑现。

**一句话结论：未达到"设计定稿，待施工"标准。端口层修复后可基本按现设计推进，心智层需要再一轮设计迭代。建议状态改为"端口层接近定稿，心智层待第二轮设计"。**

---

## 1. CRITICAL（1 项）

### C1 · "信号发现"回路未闭环——只有存储，没有发现机制

- **位置**：`technical-design.md:19`、`:23`、`:280-285`、4.1 模块表、第 6/10/11 节；`brainstorming-transcript.md:32`
- **问题**：原则一声称"事件的类型是开放字符串……由系统自己发现重要性"（:19），但该回路的全部落地只有两个静态动作：未知类型写入 `events`（:280）、`event_catalog` 登记首现时间/量级/分布（:282、:522）。:280 提到的"进入特征发现任务的候选池"**没有消费者**——4.1 模块表无此模块、第 10 节目录树无此目录、第 11 节施工顺序无此阶段、全文没有任何算法。头脑风暴中用户拍板构想的"信号重要性谱（每个用户一份私有权重表）"（transcript:32）在设计中完全消失。同时 :356 的状态融合用"可解释的加权规则"，权重必然作用于已知类型/attrs——**新发现的事件类型没有任何通道进入 StateVector**。链条在"学习机制"处断裂：输入 → 存储 →（无）→ 无输出 → 不影响行为。
- **影响**：这是文档宣称的三大核心之首。:285 自称"整个'不预设信号'原则的落地点"名不副实——系统实际退化为"开放事件总线 + 人工固定信号解释"，重要性恰恰是被预设的。头脑风暴的"微小信号可能是判断关键"（transcript:26）无法实现。
- **修复**（二者必居其一，不能维持"声称发现、实际只登记"）：
  1. 补设计：新增 `feature-discovery` 模块（输入 `event_catalog` + `events` + `feedback`，输出每账户信号权重表；如周期性统计各类型与反馈/状态变化的相关性，产出候选信号供用户确认或自动加权），新增 `signal_weights` 表与施工阶段，定义权重注入 world-model 的接口；
  2. 或诚实把原则一降级为"开放扩展、重要性人工配置"，同步修改第 0 节三回路声称。

---

## 2. HIGH（14 项）

### 2.1 学习回路与数据模型（H1–H4）

#### H1 · 表达策略是硬编码规则表，与技术约束三自相矛盾；权重无字段、无恢复、升级是永久棘轮

- **位置**：`:21` vs `:376-395`、`:525`、`:571`、`:682`
- **问题**：:21 说表达是"从反馈里学出来的策略"，4.4 给出的却是静态 JSON（allow / channel_preference / tone / max_per_day / cooldown_ms / escalation_level，:377-385）加三条写死规则（忽略 3 次 ×0.5、COMPLAINED 静默 24h、单向升级，:392-394）。这是**控制回路而非学习回路**：
  - feedback 如何更新 channel_preference / tone / max_per_day 无任何机制，:571"policy 与 routing 更新"只是断言；
  - "主动权重 ×0.5"（:392）的权重在 policy JSON 和 `policies` 表（:525：situation_id / json / updated_at）中**均无字段**，无处落地；
  - 只有降权没有升权恢复——连续忽略反复减半后，正反馈如何恢复未定义（:367 的"权重上升"指处境权重，非策略权重）；
  - `escalation_level` 作为持久字段配合"由轻到重，单向升级"（:394）是**永久棘轮**：一旦升级永远无法按反馈退回轻通道，直接否定"从反馈里学出来"。
- **影响**：:17 明确三原则是技术约束而非产品口径；当前设计正是 :21 点名反对的"规则表"。权重字段缺失使阶段 5"feedback 闭环"（:682）无法施工。
- **修复**：把 v1 规则显式定位为**冷启动先验**，给出终态学习机制（如每处境 channel/tone 的 bandit / 贝叶斯更新，feedback 作 reward）与演进接口；`policies` 增加 weight / silence_until / ignore_streak 字段并定义正反馈恢复规则；"单向升级"改为"单次表达序列内由轻到重，跨序列的通道偏好可被反馈修正"。

#### H2 · 处境回路反馈侧空心：权重无载体、重聚类无迁移语义、"关键事件"无定义者

- **位置**：`:360-368`、`:524`、`:581`、`:336`、`:565`、`:702`
- **问题**：聚类本体有机制（原型匹配 + 距离阈值，:365），但学习侧空心：
  - :367"正反馈则权重上升"——`situations` 表（:524）只有 centroid_json / label / first_seen，**无 weight、无样本计数、无 last_seen**，上升无载体也无算法；
  - :581"同类拒绝重复出现触发情境重聚类"——重聚类做什么（分裂/合并/历史重分配）、policies / intents / feedback 随 situation_id 变化如何迁移，全部未定义；:702 允许用户合并/删除处境，同样无迁移语义；
  - :336 / :565"关键事件触发"重算与评估——在"不预设信号"原则下**谁定义"关键"**？硬编码触发清单违反原则一；来自发现的重要性则依赖 C1 的缺失机制。文档没有回答。
- **影响**：处境库是连接状态与策略的枢纽。反馈语义缺失使阶段 8 完成标志"长出处境库"（:685）只是聚类输出而非学习回路；合并/删除无迁移会导致策略错位——正是 :702 自己列出的风险。
- **修复**：`situations` 增 weight / sample_count / last_seen；定义重聚类操作（分裂/合并）及策略迁移规则（继承/加权合并/重置）；把"关键事件"定义为"发现权重超阈值的事件类型"（依赖 C1），或明列 v1 触发集并书面承认其为预设。另：距离阈值的量纲/特征归一化、聚类漂移的判定标准也应给出。

#### H3 · 施工顺序不是依赖序：policy / feedback 排在其依赖之前

- **位置**：第 11 节（:676-690）vs `:374`、`:525`、`:403`、`:417`、`:547`、`:631`
- **问题**：文档声称"依赖序，非功能裁剪"（:25、:674），但：
  1. 阶段 4 建"policy + routing + 反打扰预算"（:681），而策略"每个处境一份"（:374）、`policies` 以 situation_id 为键（:525）、Intent 必带 situation_id（:237）、routing 打分含 situation_fit（:403）——**situation-engine 在阶段 8**（:685），阶段 4–7 无处境可挂，完成标志"假设备能收到'该说话了'"无法成立，文档未定义任何 bootstrap / 默认处境；
  2. 阶段 5 feedback 闭环的核心规则全是处境粒度（该处境 ×0.5、该处境静默 24h、重聚类），同样依赖阶段 8；
  3. 阶段 7 入驻产出的 PreferenceSeed（初始策略，:417）晚于其消费者 policy（阶段 4）；
  4. 阶段 7 完成标志含"初始 MemoryItem"（:547），但 memory 模块在阶段 9（:686）——产物先于承载模块；
  5. 阶段 1 完成标志"假设备能收到一条 Intent"（:678）时，Intent 的发送方 outbox 尚不存在（阶段 4 才有）；
  6. :631 联调链"ingest → world-model → policy → outbox"跳过 situation，佐证倒置并非笔误。
- **影响**：按此表施工，阶段 4 只能建悬空的全局兜底策略，阶段 8/9 到来时必须重构 policy / routing / feedback 的数据关联——正是"依赖序"声称要避免的返工。
- **修复**：situation-engine 前移到 policy 之前；或把阶段 4 拆为"全局预算 + 默认处境策略"，显式定义默认处境及向真实处境的迁移步骤；PreferenceSeed / MemoryItem 的产出与存储阶段不早于其消费者；阶段 1 标志改为"手工注入一条下行消息可达假设备"。

#### H4 · 数据模型撑不起三个回路与可解释性：产物无表、约束无字段、evidence 链断裂、承诺双源

- **位置**：第 6 节（:516-535）vs `:417`、`:392`、`:390`、`:597`、`:425`、`:529`
- **问题**：
  1. 入驻产出 TraitProfile 与 PreferenceSeed（:417、:547），第 6 节**无对应表**，trait-model 输出无家可归；
  2. 处境权重（:367）、策略主动权重（:392）、连续忽略计数、24h 静默截止、全局每日计数（:390）**均无字段**——`policies` 表只有 situation_id / json / updated_at，4.4 的 JSON 示例也不含这些；
  3. **可解释链断裂**：states.evidence_json 指向 events（:348、:353），但 `intents` 表（:526）只有 situation_id、无 state_id / evidence 引用，situations 也无触发样本引用——:597"每个 Intent 可回溯到 evidence 事件"在数据模型上**没有 join 路径**（Intent → situation → ? → events）；
  4. commitments 既是 memories.kind 之一（:425）又有独立 `commitments` 表（:529），**双事实源**，同步与级联方向未定义。
- **影响**：第 6 节是回路与可解释性的物理落地。字段缺失使阶段 3/4/5/7 的产出无法持久化；"她为什么现在开口"（:38）无法回答——这是声明的设计目标，不是锦上添花。
- **修复**：增 `trait_profiles`、`preference_seeds` 表；`situations` 增 weight / sample_count / last_seen；`policies` 的 json schema 增 weight / silence_until / ignore_streak，另设账户级日计数（表或字段）；`intents` 增 state_id（经其 join evidence）；明确 commitments 表为执行态唯一源、memories.commitment 作叙述引用并定义级联方向。

### 2.2 协议与架构一致性（H5–H9）

#### H5 · gzip 标志放在 protobuf 消息内部，按现有写法不可解析

- **位置**：`:189-192`（`EventBatch.bool gzip`）、`:556`（"port 批量 gzip"）、`:670`（proto 唯一真源）
- **问题**：若整个 EventBatch / Upstream 被 gzip 压缩，接收方必须**先解压才能解析 protobuf**，而解压决策又依赖消息内部的 gzip 字段——循环依赖（鸡生蛋）。若只压缩 events 字段，其类型是 `repeated Event` 而非 bytes，装不下压缩字节流。两种解释下当前定义都没有自洽的解析路径。
- **影响**：proto 是"唯一真源、两侧代码生成"，阶段 1 要"把协议钉死"（:635）。这是协议正确性错误，且压缩分层（传输层 vs 消息层）是端口演进的基础决策，定稿中不应存在。
- **修复**：把压缩标识移到被压缩区域之外——利用 **MQTT 5 Payload Format Indicator / Content Type** 属性带外标示编码（broker 不解析、原样转发）；或 Upstream 增加 `Compression compression` + `bytes payload`（payload 为序列化后的 EventBatch，可选 gzip），envelope 保持明文。删除 `EventBatch.gzip`，写明"先解压、后解析"顺序。

#### H6 · 断网 24h 回补的迟到事件无处理路径；时钟校正只有断言；去重无窗口

- **位置**：`:126`、`:491`、`:553-560`、`:196`、`:312`、4.2/4.3
- **问题**：端侧最多缓存 24h（:491），QoS1 至少一次（:298、:312）。重连后 24h 历史事件与实时事件混流进入 ingest，而 7.2 链条"events 落库 → world-model 增量重算 → 处境匹配"完全假设新鲜增量数据。未定义：
  - 迟到数据是否按事件 ts 回算历史 states（states 是 ts_ms 时间序列）；
  - 回补样本是否进入聚类（可能用陈旧数据新建处境或污染质心）；
  - policy 是否会对陈旧状态评估而"说昨天的话"；
  - 信封 ts_ms（发送时刻）与 Event.ts_ms（发生时刻）双时间戳以谁为融合基准；
  - :126"服务端做时钟偏移校正"**没有任何时间同步交换**（无 echo / 时间戳应答消息），偏移不可测；
  - 去重（:312）无持久化存储与窗口定义——端侧缓存 24h 意味着去重窗口至少 24h 且跨重启持久，不能只用内存 LRU。
- **影响**："断网 24h"是设计明确承诺的常态场景而非边缘 case。迟到数据处理直接决定状态时间序列与处境库的正确性，也是 `tools/replay.py`（:662）回放语义的前提。
- **修复**：定义双路径——实时路径（事件 ts 在近窗口内）驱动增量融合与 policy；回补路径只补写 events / states 历史段并更新聚类统计，**不触发主动表达**；给出 watermark / 迟到容忍窗口；以校正后的 Event.ts_ms 为事件时间基准，信封 ts 仅用于去重与排障；Heartbeat 承载 device_ts / server_ts 做简化 NTP 式偏移估计（见 H8）；dedupe 表落盘（SQLite 唯一约束 + TTL ≥ 24h）。

#### H7 · Intent ttl 无执行点，与 MQTT 离线队列 / outbox 重试相互冲突

- **位置**：`:234-236`、`:298`、`:312`、`:332`、`:395`、`:101`
- **问题**：ttl_ms"过期即丢弃，不补发"，但：
  - ttl 是**时长而非绝对截止**，起算点不明（Downstream.ts_ms？设备接收时刻？），时钟漂移下"5 分钟过期"（:101）不可执行；
  - QoS1 + broker 离线队列意味着设备离线时 Intent 在 mosquitto 排队、重连后照发——broker 无法解析 protobuf 内的 ttl；文档既未规定设备侧校验义务，也未利用 **MQTT 5 原生 Message Expiry Interval**；
  - outbox 职责是"下发与重试"（:332），重试是否检查 ttl、过期后重试是否违反"不补发"，未定义；
  - `dedupe_key`（:236）的语义（谁去重、窗口、与 intent_id 的关系）全文未解释。
- **影响**：ttl 是反打扰预算的最后一道保险丝（:388"任何模块不能绕过"）。**过期主动开口送达用户正是产品最核心的失败模式（打扰）**，当前设计把这道路障留给了运气。
- **修复**：改为绝对 `expires_at_ms`（服务器时间基准），或保留 ttl 但规定起算点并配套偏移校正；下发时设置 MQTT 5 Message Expiry Interval = ttl，让 broker 丢弃过期消息；outbox 重试前检查过期即丢弃、设备接收时二次校验；定义 dedupe_key 为跨重试幂等键并给出去重窗口。

#### H8 · presence 状态机不完整（优雅离线假在线）+ Heartbeat 引用未定义 + 存活机制三重冗余

- **位置**：`:132`、`:307-311`、`:331`、`:405`、`:519`
- **问题**（MQTT 5 规范核查，置信度高）：
  - 客户端发送 **DISCONNECT Reason Code 0x00（正常断开）时，broker 删除遗嘱、不发布**；遗嘱只在异常断开时触发。用户关 App 属优雅退出 → presence 停留 online（**假在线**），routing 的 presence 打分（:405）会误选已离线身体。标准 presence 模式需：连接时发布 retained "online"、注册 retained "offline" 遗嘱、**正常断开前主动发布 retained "offline"**（或用 MQTT 5 DISCONNECT 0x04 "Disconnect with Will Message"）、重连后发布 online 覆盖、用 Will Delay Interval 避免短暂重连抖动。文档只说"遗嘱消息 presence 让心智知道哪些身体在线"（:311），状态机缺失。
  - Upstream oneof 引用 `Heartbeat`（:132），**全文无 `message Heartbeat` 定义**——proto 无法编译。
  - Heartbeat（应用层）+ presence 遗嘱 + MQTT keepalive 构成**三重存活机制**，对单用户 v1 冗余；在线状态分散在 registry 在线表（:331）、devices.last_seen（:519）、presence 主题（:307）三处，易不一致。
- **修复**：补全 presence 状态机（online retained / 优雅离线义务 / 重连覆盖 / will delay）；Heartbeat 要么删除（存活统一靠 presence + keepalive），要么定义为**时钟校正载体**（含 device_ts_ms，服务端应答 server_ts_ms，解 H6）；在线状态以 presence / registry 为单一真源，last_seen 仅作派生缓存。

#### H9 · 模块三视图不一致 + Feedback 无消费者 + 文本对话传输无归属 + 消息计数矛盾

- **位置**：`:52-69`（架构图）vs `:320-332`（模块表）vs `:641-668`（目录树）；`:299-300`、`:223`、`:703`
- **问题**：
  1. 4.1 列 11 个模块，第 10 节 `mind/app/` 只有 9 个目录（:647-655），**缺 `trait_model/` 与 `outbox/`**——二者在架构图、模块表、联调流程（:631）中都在使用；
  2. 架构图竖向箭头（world-model→trait-model、situation→memory、policy→dialogue、memory→actuator）与 4.1 输入输出列几乎逐条矛盾：trait-model 输入是入驻对话 + 语料（:328）、memory 输入是对话 + 事件（:329）、actuator 输入是 Intent ACT（:330）、dialogue 由用户消息驱动（:327）；
  3. **Feedback 是"整套系统最重要的标签来源"（:223），但 4.1 没有任何模块以 Feedback 为输入**（ingest 输出仅 events），feedback 表（:527）的写入与消费者无主，架构图中也没有 feedback 边——三个回路共同的输入管道没有 owner；
  4. dialogue 的"用户消息"输入无传输着落：WebRTC 只分配给实时语音（:299）、HTTP+WS 只分配给 UI 数据（:300），**文本对话通道未指派**，且无模块负责 HTTP/WS 接入；
  5. :703 风险缓解写"v1 只做**三类上行两类下行**"，而 3.2 实际定义 **4 类上行**（manifest / events / feedback / heartbeat）、**3 类下行**（intent / config / request）——计数不符，且该句本身是"功能裁剪"口径，与 :25 / :674"不是功能裁剪"的约定立场冲突；
  6. 命名不统一：架构图 device-registry（:62）vs 模块表/目录树 registry（:331、:655）。
- **影响**：模块表是施工直接依据。三视图不一致使阶段 1"唯一真源"与阶段 4/5/7 的模块边界无法确定。
- **修复**：以 4.1 为准统一图与目录树（补 trait_model/、outbox/）；按表的输入输出重画数据流，补 feedback → policy / routing（及处境重聚类）边；把 Feedback 消费显式指派给 policy（或独立 learning 模块）并写入表；为文本对话指定传输与接入模块（早期建议 HTTP+WS）；修正 :703 计数或裁剪 proto，统一"终态架构"口径。

### 2.3 安全与隐私（H10–H13）

> 按 v1"单用户 / 自家 PC / 局域网"威胁模型校准为 HIGH；**H10 / H11 迁云后直接升 CRITICAL**。

#### H10 · 设备引导无配对、MQTT 无主题 ACL、凭据来源/用途/存放均未定义

- **位置**：`:543-549`（7.1 绑定流程）、`:304-310`（3.7 鉴权与主题）、`:453`（core"加密"）
- **问题**：绑定流程是"App 启动 → 自生成 device_id / keypair → MQTT 连接 → registry 注册"，**全程无服务端审批 / 带外配对**；"每设备一对 username/password"但凭据由谁签发、如何与 device_id 绑定未写；keypair 在 v1 无用途（mTLS 明确是 v2）；主题 `v1/{account_id}/{device_id}/...` 无任何 ACL 规定；Android 侧凭据存放仅"加密"二字，无 Keystore 方案。
- **攻击场景**：同一局域网内任意设备（访客手机、被入侵 IoT、恶意路由器）无需配对即可连 broker、自报 device_id 注册进账户；因无 ACL，可订阅 `v1/#` 读取所有 down 主题里的 Intent.text（对话内容、记忆衍生话术），向任意 device_id 的 up 主题灌伪造事件 / Feedback，或发 ConfigUpdate（:248）关闭传感器 / 拉高采样。
- **修复**：带外配对（PC 显示 QR/PIN，App 扫码，registry 须用户确认才注册）；凭据由服务端签发并绑定 device_id；mosquitto ACL 强制每凭据只能 pub/sub 自己的 `v1/{account}/{device}/#`、禁止通配订阅；keypair 要么 v1 即用于 challenge 签名、要么删除 v1 生成步骤明确推迟 v2；Android 用 Keystore / EncryptedSharedPreferences 存凭据。

#### H11 · App UI 数据通道（HTTP + WebSocket）无鉴权与会话设计

- **位置**：`:300`、`:322`（ingest 鉴权只覆盖 MQTT）、`:612`（mind:8000）
- **问题**："历史、记忆、设置"走 HTTP+WS，但全文无该通道的鉴权 / 会话 / 权限设计；WebRTC 实时语音（:299）信令鉴权同样未定义。
- **攻击场景**：LAN 任意设备直接访问 PC 8000 端口，GET 全部对话历史 / 记忆 / 心理状态、改设置、删记忆，无需任何凭据。**这是全系统最敏感数据的未授权读写面。**
- **修复**：为 HTTP/WS 设计独立会话（绑定后签发 token，每请求校验 account/device 权限），WS 连接鉴权 + 超时，WebRTC 信令复用同一鉴权；8000 默认绑 127.0.0.1，仅经反代 / TLS 暴露给 App。

#### H12 · 明文端口与无鉴权组件暴露、TLS 证书生命周期未定义

- **位置**：`:609-615`（compose）、`:592`（传输）
- **问题**：compose 暴露 1883（明文 MQTT）/ 8883 / 8000 / 11434；声称"MQTT over TLS 1.3"但 1883 仍开；ollama 11434 默认无鉴权；端口未指定绑定地址（默认 0.0.0.0）；TLS 证书如何生成 / 分发 / 校验、Android 是否 pinning 全无规定。
- **攻击场景**：LAN 嗅探者抓 1883 明文拿到 username/password 与全部事件 / 意图；任意 LAN 设备调用 / 拉删 ollama 模型、耗算力；自签证书若无 pinning，Android 端要么信任用户 CA 要么关校验 → LAN 中间人。
- **修复**：关闭 1883 仅留 8883；ollama 绑 127.0.0.1 或加反代鉴权、不对外；compose 显式 127.0.0.1 绑定 + 防火墙；定义证书生命周期（本地 CA / 自签 + Android network-security-config pinning，或提前 mTLS），禁止明文回退。

#### H13 · "卸载即焚"不成立 + 删除级联与 append-only 冲突（核心隐私承诺设计性落空）

- **位置**：`:429-430`（4.7）、`:614`（./data 卷）、`:521`（events 只增不改）、`:528`（embedding）、`:491`（端侧缓冲）、`:38`（可遗忘目标）
- **问题**：
  - :430"卸载即焚：本地数据库随应用删除"，但**权威库在 PC `./data`**（9.1），且 :498 明确端侧"不保存长期记忆"。卸载 Android App 只删手机端 24h 环形缓冲，PC 侧 events / states / memories / conversations 全留存——"应用"指谁、"焚"如何触发，架构上无法兑现；
  - :521 events"只增不改"与 :429"删除级联到派生项"冲突：删记忆后 source events 仍在、states.evidence_json 仍引用、situations 质心 / policies 权重仍含派生信息、embedding 向量是否同删未定义；events 无保留期 / TTL；
  - 派生聚合不止 memories：event_catalog.stats 是 events 的聚合、策略权重是 feedback 的聚合——级联则质心需重算、统计需回滚（与在线聚类状态冲突）；不级联则"她记得什么"页删了但处境库与策略仍保留痕迹，可遗忘名不副实。
- **泄露场景**：用户以为卸载即清除心理画像，实际 PC（或未来云端）永久留存；二手转卖 PC / 云租户残留 → 完整行为 / 心理画像泄露。
- **修复**：明确权威库位置与"卸载即焚"真实语义（App 卸载 / 账户注销触发服务端数据删除流程，或改文案为"端侧缓存即焚"）；定义删除分层——"运行期只增、遗忘流程可 tombstone / 物理删除"；级联范围 memories → embedding → source events → states.evidence 重算 / 标记失效 → situations / policies 待重聚类；为 events 设保留期与用户可触发全量删除；audit_log 记录删除动作本身但不保留被删内容。迁云后残留风险升 HIGH/CRITICAL。

### 2.4 可用性（H14）

#### H14 · 身体"本地降级"只有职责声明、无任何落地；心智在个人 PC 上，宕机是每日常态

- **位置**：`:79`（三层职责）、第 5 节、第 9 节、`:440`、`:529`、`:468`
- **问题**：:79 把"本地降级"划给身体层，但全文没有定义心智不可达时身体的行为：executor 是否执行缓存意图、对话 UI 离线时显示什么、commitments / remind.schedule 到期由谁触发——actuator 在心智侧，设备侧 service/ 虽有闹钟（:468）却无本地提醒兜底设计。PresencePolicy 的 battery_floor"主动降级"（:181）只是感知层降级。而部署是用户个人电脑（:8、第 9 节），**关机 / 睡眠即心智离线，Android 身体每天都会面对"心智不在"**。
- **影响**："一个心智多个身体"的可用性前提是心智可达。单机部署使心智宕机成为高频事件：身体无降级则日常体验是"她死了"，定时承诺（秘书能力核心）在宕机期间全部失效。
- **修复**：第 5 节增"离线降级"小节：定义心智不可达检测（presence / 心跳超时）与身体行为矩阵（继续采集 + 缓存、未过期缓存意图执行或全部丢弃、对话显示离线态、到期承诺的本地闹钟兜底——需心智在线时**预下发提醒计划**，协议相应增加该语义）。若 v1 明确不做本地兜底，应从 :79 删去"本地降级"并列入风险表，不能保留无设计的职责。

---

## 3. MEDIUM（12 项）

### M1 · 单份心智无备份与恢复设计；重启即绕过反打扰预算

- **位置**：`:33`、`:614`、`:622`、`:388-395`、`:430`、第 12 节
- **问题**：心智"只在账户层存在一份"，SQLite 落在 PC 本地 volume，全文无备份策略；:430"不做云端备份"只覆盖 Android 端，**PC 磁盘故障即人格 / 记忆 / 处境库全灭**，风险表未列此项。事件处理用"asyncio + 内存队列"，崩溃 / 重启丢失在途消息；全文没有任何恢复流程（"恢复"一词零出现）：从哪个 ts 续算融合、滑动统计如何重建、outbox 重试态如何恢复均未定义。反打扰预算的日计数 / cooldown / 静默截止无持久化字段（见 H4），内存实现意味着**重启即预算清零**——"任何模块不能绕过"的系统级约束被重启绕过。
- **修复**：预算计数 / 静默截止持久化；定义 mind 启动恢复流程（从 states / events 重建滑动窗口、按 intents.status 恢复 outbox、QoS1 重传 + 幂等去重兜底）；PC 端 SQLite 定期加密备份 / 导出（哪怕本机另一磁盘）；"单盘故障"列入风险表。

### M2 · LLM 出机数据流"蒸馏"未定义、本地/云切换无知情同意

- **位置**：`:596`、`:414`、`:624`
- **问题**："只发送蒸馏后的上下文"中"蒸馏"无字段级定义；对话历史、memories.content、states 向量、通知片段、TraitProfile 哪些出机未列；本地 ↔ 云切换无用户告知 / 同意设计。用户配云端 endpoint 后，心理状态 / 记忆 / 第三方通知内容被发往第三方 LLM 供应商，无最小化边界与告知。
- **修复**：定义字段级 egress 白名单（哪些类别可出机、哪些必须本地）；切换云端显式告知 + 同意；通知片段 / 心理向量默认不出机；每次 egress 记入 audit_log。迁云后升 HIGH。

### M3 · 通知正文按需上传仅口头约定，无技术强制，与红线 / append-only 冲突

- **位置**：`:483`、`:87-89`、`:521`
- **问题**："一次性读取、只上传必要片段、用完即弃"无片段大小上限、无 TTL / 留存约束、无 audit；片段进 messages / memories 即持久化，与"用完即弃"及 events append-only 冲突；3.1"原始数据不出机"红线被此例外突破而无协议层护栏。代拟回复时第三方消息正文（含他人 PII）出机到 PC，进而可能进云端 LLM（M2）并被记忆抽取永久留存。
- **修复**：协议层加 consent token + 片段大小上限 + TTL 字段 + 强制 audit；明确该路径数据不入 events / memories 持久层（或单独加密短存）；ingest 对正文类内容做 schema 约束与拒绝；与 3.1 红线对齐说明例外边界。迁云后升 HIGH。

### M4 · 静态加密"可选"，对行为/心理数据不足；./data 卷与日志无保护

- **位置**：`:595`、`:614`、`:491`
- **问题**：SQLCipher 为"可选口令加密"，默认不加密；./data（sqlite / 日志 / protobuf 归档）无权限 / 保护规定；日志脱敏未定义；Android 24h 缓冲加密未明确。PC 被恶意软件 / 家庭成员 / 维修 / 失窃访问 → 完整心理画像明文可读。
- **修复**：默认开启静态加密（SQLCipher 或 OS 级）+ 密钥管理方案；./data 权限最小化；日志脱敏与保留期；Android 缓冲用 Keystore 加密。迁云后升 HIGH。

### M5 · actuator 保险丝覆盖范围模糊 + 间接提示注入面

- **位置**：`:436-442`、`:483`、`:219`
- **问题**："所有对外产生副作用的动作产出草稿 + 一键确认"，但 calendar.write / remind.schedule 是否属"对外副作用"未明确（draft.message / draft.report 明确草稿，calendar.write 无草稿限定）；工具暴露给对话模型，而通知正文与 Feedback.note 等不可信内容会进入 LLM 上下文，无注入防护。第三方通知 / 恶意 note 内嵌指令 → 诱导模型直接 calendar.write 写日历 / 发会议邀请、remind.schedule 设闹钟，或 calendar.read 读日程后经 draft.message 外泄。
- **修复**：明确每个工具的确认门（calendar.write / remind.schedule 同样草稿 + 确认，或读写分离权限）；对进入上下文的不可信内容做隔离 / 标注（spotlighting）、工具调用白名单与参数校验；calendar.read 结果不得自动进入对外草稿。

### M6 · 无上行限流/配额、Feedback 无归属校验、attrs 无校验可走私原始数据、audit 必记清单未定义

- **位置**：`:189-220`、`:199`、`:280`、`:388-395`、`:531`、`:599`、`:601`
- **问题**：反打扰预算只限下行 Intent，上行无服务端速率 / 配额（批量是端侧约定）；Feedback 无校验（intent_id 是否属该 device / account、reaction 合法性），**伪造 COMPLAINED 可触发静默 24h + 降权 + 重聚类，毒化学习回路**；attrs 为开放 map<string,string> + 未知 type 必存、无内容 / 大小校验——恶意 / 有 bug 的端侧 SDK 可把原始音频 base64 塞进 attrs 上传并永久留存，突破"不做常驻录音上传"红线而 ingest 不拒；gzip 无解压炸弹防护；audit_log 有表但必记动作清单与 actor 语义未定义。三条隐私红线"写进任何实现的第一行注释"（:601）= **注释级约束，非架构强制**；"设备不直连 LLM / DB"是拓扑声明，无网络 / 协议层保证。
- **修复**：服务端 per-device 速率 / 配额 + 消息大小上限 + gzip 解压上限；Feedback 校验归属与去重、异常反馈检测；ingest 对 attrs 做大小 / 类型 / 内容校验（禁二进制 blob）；红线落为技术控制（egress 白名单、网络策略禁止设备直连 LLM）；定义 audit_log 必记敏感操作（删除、凭据签发、配置变更、通知片段读取、LLM egress）与 actor 语义。迁云后升 HIGH。

### M7 · sender_hash / ssid_hash 无盐 / HMAC，低熵输入可字典还原

- **位置**：`:266`（sender_hash）、`:273`（ssid_hash）
- **问题**：两个哈希字段未规定盐或 HMAC。拿到 DB（PC 物理访问 / 云泄露）或嗅探 1883（H12）者，对低熵 SSID / 常见联系人名字典爆破，还原社交关系与位置轨迹（SSID → 地点）。
- **修复**：改为 per-account 密钥 HMAC（密钥存 PC 安全区 / Android Keystore）或加盐 + 密钥；禁止无盐哈希；评估是否真需要 sender 标识（最小化）。

### M8 · 能力 kind 与事件 type 两套命名空间对不上，且无映射定义

- **位置**：`:166`（SensorCapability.kind）vs `:265-276`（事件 type）、`:172`（ActuatorCapability.kind）
- **问题**：能力侧 `mic.energy / mic.scene` 对事件侧 `audio.energy / audio.scene`；能力侧 `light / battery` 无域前缀，事件侧却是 `env.light / power.battery`；`usage.app / motion.step / notif.meta` 两边一致，其余错位；全文没有 capability.kind → event.type 的映射。执行器侧 `haptic / led / widget / notification` 同样无域前缀，命名风格不统一。
- **修复**：统一两套命名空间（都带域前缀），或在 3.3 / 3.5 之间补一张 kind ↔ type 对照表。

### M9 · 四个版本标记并存，语义边界与协商规则未定义

- **位置**：`:127` / `:140`（schema_version）、`:158`（protocol_version）、`:305-307`（主题 v1/）、`:120`（package port.v1）、`:289-292`
- **问题**：schema_version 与 protocol_version 的语义边界、谁兼容谁、如何协商完全没定义；3.6 的 force_upgrade 只看 schema_version，protocol_version 起什么作用不明。
- **修复**：明确二者职责（如 protocol_version = 端口协议大版本、schema_version = 消息体 schema 修订）或合并为一个；说明与主题 v1/、package v1 的对应关系。

### M10 · Android 权限 / 前台服务 / 合规细节不完整（事实核查，置信度高）

- **位置**：`:454-480`（5.1 / 5.2）、`:701`（风险缓解）
- **核查结论**：
  1. **精确闹钟**：Android 12 引入 SCHEDULE_EXACT_ALARM（特殊访问，用户可撤销）；Android 13 的 USE_EXACT_ALARM 受 **Play 受限权限政策**约束——仅核心功能是闹钟 / 计时器 / 日历事件通知的应用可声明，**本产品（陪伴 / 助理）大概率不符合资格**；Android 14 起面向 API 33+ 的新装应用 SCHEDULE_EXACT_ALARM **默认拒绝**，需 canScheduleExactAlarms() 检查并引导授予。:479"精确闹钟 配合 Doze"过于轻描淡写，应优先 WorkManager / setAndAllowWhileIdle 等非精确方案并写明降级策略。
  2. **常驻麦克风 VAD**：Android 14+ 强制声明 `foregroundServiceType="microphone"` + FOREGROUND_SERVICE_MICROPHONE + RECORD_AUDIO（while-in-use）；Doze 白名单（REQUEST_IGNORE_BATTERY_OPTIMIZATIONS）**只豁免 Doze 部分限制，不豁免 App Standby Buckets，更挡不住国产 OEM 激进杀后台**，且该权限受 Play 政策约束。需补 FGS 类型声明、白名单实际边界、OEM 适配、常驻通知与耗电合规。
  3. **UsageStatsManager**：PACKAGE_USAGE_STATS 是特殊访问（设置里授予，非运行时弹窗），60s 轮询可行但数据有粒度 / 延迟，Doze 下可能推迟；5.2 应注明引导路径。
  4. **NotificationListenerService**：sender 并非纯元数据——须本地读 `Notification.extras`（EXTRA_PEOPLE / EXTRA_TITLE / MessagingStyle）解析发送者再哈希。"只取元信息不取正文"指**不上传正文**，但本地仍须读内容；5.2 / 5.3 应澄清，避免"完全不碰正文"的误读。
  5. **ActivityRecognition**：`ActivityRecognitionApi` 已废弃，应改用 `ActivityRecognition.getClient(context)` 的 ActivityRecognitionClient；Android 10+ 需运行时 ACTIVITY_RECOGNITION 权限。
- **修复**：5.1 / 5.2 按上述逐条补全；把"精确闹钟 Play 资格"与"OEM 杀后台"列入风险表并给出降级方案。

### M11 · 与头脑风暴拍板决策的偏离未记录，两项北极星指标无机制

- **位置**：`brainstorming-transcript.md:23-28`、`:31-36`、`:55-58` vs 设计全文（详见第 6 节比对表）
- **问题**："权限常开、开机即全量授权"被改为渐进引导 + 按需申请（更贴合 Android 现实，但未记录推翻理由）；"端侧轻量模型跑高频时机判断"被**有意反转为决策集中式**（:721 明确"端侧自治决策不采用"，取舍可辩护但无记录）；无障碍执行路径推迟（:712）；北极星 4 指标中**"预测提前量"与"你怎么知道时刻"无对应机制**——世界模型是被动 5 分钟评估，无预测组件，且全文无指标 / 可观测性章节。
- **修复**：文档显式记录各偏离及理由（ADR 形式）；补指标采集与可观测性设计；"预测性在场"若保留为北极星，需补预测机制或降级该指标。

### M12 · "终态架构、不分版本"声称与文档实况不符：学习核心无终态设计、无演进路径

- **位置**：`:15` / `:25` vs 全文至少 8 处 v1 限定（:310、:356、:362、:430、:514、:535、:622、:703）
- **问题**：若 v1 标记只是施工顺序占位，文档应给出每项的终态形态与演进路径。对照之下存储层至少有"schema 兼容 PG"（:514）与"存储层抽象"（:705）作演进落点，**学习层什么都没有**：加权规则 → 如何演进到学习出的重要性、原型聚类 → 终态算法、固定衰减 → 学习策略，全文没有任何设计或接口预留。
- **影响**："终态"声称是这份文档的立身之本；现状实为"v1 启发式架构 + 终态口号"。施工队会把启发式当终态建，未来引入学习机制需重构融合 / 聚类 / 策略三个核心模块——正是声称要避免的返工。
- **修复**：为每个 v1 启发式补终态形态与演进接口（world-model 预留权重注入点、situation-engine 预留可替换 clusterer、policy 预留 strategy updater），说明启发式如何作为冷启动先验被替换；或把第 0 节修订为"终态端口 + 可演进心智"；统一"不分版本"措辞（区分"产品无 MVP 版本"与"协议 / schema 版本"两个概念）。

---

## 4. LOW（13 项，措辞与清理）

| # | 位置 | 问题 | 建议 |
|---|---|---|---|
| L1 | :500 | 标题"表达的四种形式"实列五种（SPEAK/NOTIFY/ASK/ACT/HINT，与 IntentKind 5 枚举一致） | 改"五种形式" |
| L2 | :504 vs :711 | TTS 一处写死"系统 TTS"、12 节仍列未决 | 统一口径（暂定 + 见未决项，或移除未决） |
| L3 | :283 | 命名规则"域.动作"与实例不符（usage.app / sys.screen 等第二段全是名词） | 改"域.对象/域.名称" |
| L4 | :136-146 | Downstream 缺 account_id / msg_id，与"统一封装含身份"（:115）不符；下行去重键与 :312 口径不一 | 补 account_id，明确下行去重键 |
| L5 | :155 / :229 | 内层消息与 envelope 重复身份字段（manifest.device_id、Intent.intent_id） | 内层去重 |
| L6 | :290 | `ConfigUpdate{force_upgrade:"true"}` 写法与 `map<string,string> kv` 定义（:249）不符 | 改 `kv={"force_upgrade":"true"}` |
| L7 | :62 vs :331 | device-registry / registry 命名不统一 | 统一为 registry |
| L8 | :416 vs :548 | 入驻"主动问 3-5 个问题" vs 当天"不主动开口" | 定义"主动开口"= unsolicited，对话内提问不算 |
| L9 | :201 | local_ctx 预设 home/office/transit 与"不预设处境"有张力 | 明确其仅为聚类输入特征、不参与处境判定 |
| L10 | :394 | "不能反向突然加重"句意混乱（反向是减轻） | 改"只能逐级由轻到重，不能跨级突然加重" |
| L11 | :491 / :462 | 24h 环形缓冲 / 离线队列未规定落盘——"后台被杀"（:701）下承诺不可靠；QoS1 发送后 PUBACK 前进程被杀，msg_id 持久化同样取决于介质 | 明确落盘（SQLite/文件）+ 容量上限 + 按 ts 淘汰 + 重启恢复 |
| L12 | :402-410 / :299 / :388-395 | 多设备仲裁、WebRTC 语音通道、六重节流叠加对单设备 v1 偏重 | 标注"多设备/后续阶段启用"，单设备直通；语音待 TTS 选型定了再接，早期对话走文本 |
| L13 | :514 / :623 | "表结构与 PostgreSQL 兼容"夸大（类型系统不同：TEXT vs JSONB、BLOB vs bytea/vector、自增语法） | 改"可移植 SQL 子集 + 迁移类型映射"；另注：Python sqlite3 是阻塞 API，asyncio 下须 aiosqlite 或 run_in_executor |

---

## 5. 技术事实核查结论（B1–B8）

> 判定基于文档原文与可验证外部事实；出处见第 10 节。

### B1 · MQTT 5 遗嘱 + retained presence（:307 / :311）——**不严谨/不完整**（置信度：高）

MQTT 5 规范：客户端发送 DISCONNECT Reason Code 0x00（正常断开）时，broker **删除遗嘱、不发布**；遗嘱只在异常断开（网络断、keepalive 超时）时触发。标准 presence 模式需：连接时发布 retained "online"、注册 retained "offline" 遗嘱、正常断开前自己发布 retained "offline"（或 DISCONNECT 0x04 请求发遗嘱）、重连后 online 覆盖、Will Delay Interval 防抖。按文档现写法，设备优雅退出后 presence 停留 online（假在线），routing presence 打分（:405）误判。→ 已并入 H8。

### B2 · QoS1 + msg_id/event_id 幂等去重（:312）——**正确，但需补窗口/存储**（置信度：高）

QoS1 = 至少一次，PUBACK 丢失带 DUP 重传、会话恢复重投，接收端必须幂等去重——说法成立。但去重需持久化已见 id 存储 + 覆盖离线队列时间窗（端侧缓存 24h → 窗口 ≥ 24h，跨重启持久，不能只用内存 LRU）。→ 已并入 H6。

### B3 · Protobuf"字段只增不删不改号"（:289）——**不严谨（安全但过严）**（置信度：高）

规范实践是：**可以删字段，但必须把字段号和字段名都 `reserved`**（`reserved 4, 5; reserved "old_field";`），禁止复用号/名。"只增不删"不是 protobuf 硬性要求，当铁律会导致字段无法清理。建议改为"删字段必须 reserved 号与名、永不复用"。

### B4 · EventBatch 内置 bool gzip（:191、:556）——**有误/整包 gzip 理解下不可行**（置信度：高）

整包压缩时标志在压缩区内，先有鸡还是先有蛋；bool gzip 只有在"压缩的是消息内某个 bytes 子字段、envelope 不压缩"时才可行。MQTT 5 的正确带外机制是 Content Type 属性（0x03）+ Payload Format Indicator（0x01），或 User Property 放 content-encoding；broker 不解析、原样转发。→ 已并入 H5。

### B5 · Android 可行性（5.1 / 5.2）——**方向正确，多处不严谨/不完整**（置信度：高）

逐项结论见 M10：UsageStatsManager 60s 轮询可行（特殊访问）；NotificationListenerService 可行但 sender 需本地读 extras；ActivityRecognitionApi 已废弃（用 ActivityRecognition.getClient）；精确闹钟受 Android 14 默认拒绝 + Play USE_EXACT_ALARM 资格限制（本产品大概率不符合）；常驻麦克风需 Android 14 microphone FGS 类型，Doze 白名单边界有限。

### B6 · SQLite WAL + asyncio / PG 兼容 / 万条暴力余弦（:514 / :535 / :623）

- **WAL + 单写者：正确**（置信度高）。WAL 多读单写契合单用户；但 Python sqlite3 是阻塞 API，须 aiosqlite 或 run_in_executor，否则阻塞事件循环。
- **"表结构与 PG 兼容"：不严谨（夸大）**（置信度高）。类型系统不同，应写"可移植 SQL 子集 + 存储层抽象 + 迁移类型映射"。→ L13。
- **万条记忆 BLOB embedding + 暴力余弦：正确**（置信度高）。1 万条 × 768 维 × 4B ≈ 30MB，单次查询约 7.7M 次乘加，numpy 毫秒级，单机单用户完全够用，无需向量库。:535 结论成立。

### B7 · WebRTC VAD vs Silero VAD 并列候选（:713）——**并列合理，但非同一量级，宜注明倾向**（置信度：高）

许可证：Silero MIT、WebRTC VAD BSD-3。体积：Silero ONNX 约 1–2MB（v4≈1.72MB、v6≈2.2MB），WebRTC 数百 KB 级。精度（官方多域 ROC-AUC）：WebRTC≈0.73，Silero v4≈0.91、v6≈0.97；噪声集（ESC-50）上 WebRTC≈0、Silero v6≈0.87。速度：WebRTC µs 级/帧更快，Silero 单核仍远快于实时（32ms 块约 220–240µs）。对"常驻麦克风、真实噪声环境"的手机场景，**建议默认倾向 Silero，WebRTC 仅作超轻量降级备选**，而非完全对等的二选一。

### B8 · 从手机传感器推断 energy / social_battery / cognitive_load / affect / arousal（:339-356）——**工程启发式可接受，科学效度有限，措辞略有夸大**（置信度：中高）

数字表型（digital phenotyping）文献表明被动手机传感与心理构念的关联普遍偏弱且不稳定：StudentLife 的严格再分析显示样本外压力预测接近随机；构念审计发现标签跨数据集含义不一致、传感器特征与心理量表相关仅 0.1–0.27；综述明确"用常见手机传感器检测情绪/主观压力很可能是挑战"——手机感知的是"设备交互"而非"人本身"。这些细分构念缺乏个体级实时推断的验证。文档已设护栏（confidence、evidence、低置信偏沉默 :355、可解释加权规则、用户命名处境），作为**启发式 + 反馈校准**是负责任的工程做法；但把启发式直接命名为"精力值/社交电量"而未声明其代理假设性质，略有夸大。**建议加一句："这些构念是启发式代理、非心理测量，效度有限，靠 Feedback 持续校准"**——与转录"开口即实验"一致。

---

## 6. 与头脑风暴决策的偏离比对

### 用户拍板 6 条决策

| 转录决策（行号） | 设计对应 | 判定 |
|---|---|---|
| 1 不分版本、冲终态、不搞 MVP（:23） | 0 节声称终态、只排施工顺序（:15/:25） | **部分偏离**：全文 v1/v2 标签 + :703"v1 只做三类上行两类下行"是裁剪口径（H9/M12） |
| 2 不预设信号、全量留存、自动发现特征（:24） | 开放 type、未知必存（:280）、event_catalog（:282/:522） | **存储忠实落实 ✓，学习机制缺失**（C1） |
| 3 权限常开、开机即全量授权（:25） | 引导用户逐项开启（:480）、CapabilityRequest 按需申请并展示理由（:252-256） | **偏离**：改为渐进式/按需授权（更贴合 Android 特殊访问现实，但应记录推翻理由） |
| 4 开放信号架构、信号即插件（:26） | 新类型只需设备端实现、云端不发版（:281） | **忠实落实 ✓** |
| 5 开口即实验、每次开口校准理解（:27） | Feedback 回路（:208-223）、7.3/7.4、沉默降权（:392） | **忠实落实 ✓**（但学习侧空心，H1/H2；校准只及 policy/routing，未及 trait/world-model） |
| 6 价值观边界、不替代真人社交（:28） | 非目标（:46）、红线（:601） | **忠实落实 ✓** |

### 架构要点

| 转录要点 | 设计现状 | 判定 |
|---|---|---|
| 端侧做高频时机判断 / 端云分工（:17/:34） | 决策集中式（:36）、身体不自行决定开口（:79/:496）、:721 明确"端侧自治决策不采用" | **重大偏离（有意反转）**：取舍可辩护（一个心智），但未记录推翻理由 |
| 执行路径 = 无障碍自动化 + 系统 API 混合（:36） | :712 未决"无障碍 v1 不做，ACT 先产出草稿" | **偏离/推迟**（已列入未决项，可接受） |
| 麦克风常开 + 低功耗 DSP 热词检测（:33） | 端侧 VAD + 声学场景，无热词 | **部分偏离**（与"不预设唤醒"一致，可接受） |
| 信号重要性谱（每用户私有权重表）（:32） | 仅处境级权重随反馈上升（:367） | **缺失**（C1） |
| 五层闭环：感知→建模→时机→行动→关系（:31） | sensors/ingest → world-model/trait → situation/policy → actuator/executor → memory/feedback | **大致对应 ✓**（关系层的记忆回访/异常分级/拟生命节律/预测性在场未设计） |

### 北极星指标（transcript:55-58）

| 指标 | 设计对应 | 判定 |
|---|---|---|
| 接话率 | routing response_rate（:404） | ✓ |
| 打扰率 | 反打扰预算（:388-395） | ✓（约束存在，但无指标采集） |
| 预测提前量（状态变化前 N 分钟就位） | 无——世界模型被动 5 分钟评估，无预测组件 | **缺失** |
| "你怎么知道"魔法时刻周频次 | 无——全文无指标/可观测性章节 | **缺失** |

扩充方向（TRAE AI 建议，非用户拍板）：键盘节律 ✓、Wi-Fi/充电 ✓、会前简报 ✓、文风代写 ✓、小组件 ✓、忘却权 ✓；消费信号、声音副语言、蓝牙耳机、个人时区、人生阶段漂移、记忆回访、消息分流、决策陪练、通话模式、拟生命节律、预测性在场等未纳入（遗漏严重度低）。

---

## 7. 核实为正确 / 做得好的设计（给施工队的定心丸）

**事实核查确认成立**：

- QoS1 + msg_id/event_id 幂等去重方向正确（B2，需补持久化窗口）；
- SQLite WAL 单写者契合单用户（B6，需异步驱动）；
- **万条记忆暴力余弦完全够用**（B6：~30MB、numpy 毫秒级，无需向量库）；
- Python 3.12 + FastAPI 选型克制合理，单用户不需要 Go 吞吐；
- Silero / WebRTC VAD 并列候选合理（B7，宜注明倾向）；
- 心理推断的护栏设计（confidence / evidence / 低置信偏沉默）是负责任的工程做法（B8）。

**设计亮点**：

- 心智/身体彻底分离，端口是唯一耦合面，三原则自洽互强；
- proto 唯一真源 + 两侧代码生成 + **假设备先行钉协议**（9.3）——全文性价比最高的工程判断；
- "沉默是合法输出，不是失败"（:409）与反打扰预算作为不可绕过的系统级约束（:388）；
- 草稿 + 一键确认保险丝（:442）——"不是权限墙，是保险丝"的定位准确；
- 事件最小化 / 端侧 VAD / 原始音频不出机、每设备可吊销凭据、evidence 可解释链、audit_log 表、记忆可查可删 UI、本地模型可选、不做跨用户训练红线——隐私意识明显高于一般产品；
- 开放 type 必存 + event_catalog 登记（存储侧忠实落实"不预设信号"）；
- 拒绝反馈闭环中"拒绝不一定说明时机错，也可能是处境划错了"（:584）的区分，是系统能迭代的关键洞察；
- 前 5 步施工不依赖手机（:690），协议和心智先于身体——刻意且正确。

---

## 8. 修复优先级路线图

| 优先级 | 内容 | 对应发现 | 时机 |
|---|---|---|---|
| P0 | **协议钉死前必修**：gzip 带外标示；ttl → expires_at + MQTT5 Message Expiry；presence 状态机 + Heartbeat 定义或删除；时钟校正与迟到数据双路径；dedupe 持久化；配对 / 凭据签发 / 主题 ACL / HTTP 鉴权；删除分层语义 | H5–H8、H10、H11、H13、H6 | 阶段 1 施工前（端口是唯一耦合面，返工成本最高） |
| P1 | **心智层第二轮设计**：三回路学习机制（feature-discovery + signal_weights；policy 学习机制 + 权重字段；处境权重 / 重聚类迁移），或诚实降级第 0 节声称；数据模型补全（trait_profiles / preference_seeds / intents.state_id / 预算字段 / commitments 单源）；每个 v1 启发式的终态演进接口 | C1、H1、H2、H4、M12 | 阶段 3 施工前 |
| P2 | **重排施工依赖序**：situation-engine 前移或默认处境占位；种子/记忆先于消费者；统一模块三视图、Feedback owner、文本对话传输；修正 :703 计数 | H3、H9 | 阶段 1 前更新第 11 节 |
| P3 | **可用性设计**：离线降级行为矩阵 + 提醒计划预下发；备份/恢复流程；预算计数持久化；单盘故障入风险表 | H14、M1 | 阶段 4 施工前 |
| P4 | **安全加固**：egress 白名单 + 切换知情；默认静态加密；HMAC 哈希；上行限流 + Feedback 归属校验 + attrs 校验；actuator 确认门全覆盖 + 注入隔离；audit 必记清单；关闭 1883 / ollama 绑本地 / 证书 pinning | M2–M7、H12 | 阶段 1–2 起逐步 |
| P5 | **Android 合规补全**：精确闹钟 Play 资格与降级、microphone FGS 类型、特殊访问引导、ActivityRecognitionClient、sender 本地提取澄清、缓冲落盘 | M10、L11 | 阶段 6 施工前 |
| P6 | **记录偏离与补指标**：ADR 记录对头脑风暴决策的推翻理由（权限常开→渐进、端侧时机→集中性）；补北极星指标采集与可观测性；预测提前量补机制或降级指标；措辞清理（L1–L13） | M11、LOW 全部 | 随第二轮设计 |

**状态建议**：`设计定稿，待施工` → **`端口层接近定稿（P0 修复后），心智层待第二轮设计`**。

---

## 9. 审计局限与无法核实项

- **OEM 杀后台行为**：国产 OEM 各机型对 Doze 白名单的实际豁免边界属经验性结论，无单一权威出处，无法逐机型核实，仅方向性判断（置信度中）。
- **心理构念效度**：现有文献多为群体/日级压力-情绪预测，针对 social_battery / cognitive_load 等细分构念的个体级实时推断**直接验证证据不足**——判定为"效度有限、缺乏验证"，而非"已被证伪"（置信度中高）。
- **转录原始分享链接**（share.traecontent.cn）未访问，比对仅以本地转录文件为准。
- 本审计为纯设计阶段审计，无代码可运行验证；所有行号以 v1.0（2026-12-04）文档为准，文档修订后需重新定位。
- B7/B8 的部分预印本出处由事实核查智能体检索提供，个别链接（如 medRxiv 再分析 DOI）未经二次独立验证，引用时以描述性结论为准。

---

## 10. 参考出处（事实核查依据）

**协议与语言**

- OASIS MQTT 5.0 规范（遗嘱 / DISCONNECT 0x00 与 0x04 / Will Delay / Message Expiry / Payload Format Indicator / Content Type）：https://docs.oasis-open.org/mqtt/mqtt/v5.0/csprd02/mqtt-v5.0-csprd02.pdf
- EMQX：遗嘱消息的使用：https://www.emqx.com/en/blog/use-of-mqtt-will-message
- HiveMQ：MQTT 5 Essentials Part 8 — Payload Format & Content Type：https://www.hivemq.com/blog/mqtt5-essentials-part8-payload-format-description/
- Protobuf Language Guide (proto3) — Reserved Fields / Updating A Message Type：https://protobuf.dev/programming-guides/proto3/#reserved

**Android**

- ActivityRecognitionApi（已废弃）：https://developers.google.com/android/reference/com/google/android/gms/location/ActivityRecognitionApi
- ActivityRecognition.getClient：https://developers.google.com/android/reference/com/google/android/gms/location/ActivityRecognition
- Android 14：精确闹钟默认拒绝：https://developer.android.google.cn/about/versions/14/changes/schedule-exact-alarms
- Android 14：前台服务类型强制声明：https://developer.android.com/about/versions/14/changes/fgs-types-required
- Google Play 受限权限政策（USE_EXACT_ALARM / 电池优化白名单）：https://support.google.com/googleplay/android-developer/answer/16558241

**端侧模型**

- Silero VAD Quality Metrics（ROC-AUC / 体积 / 许可证）：https://github.com/snakers4/silero-vad/wiki/Quality-Metrics
- Silero vs WebRTC VAD 对比：https://www.cekura.ai/blogs/what-is-silero-vad

**数字表型 / 心理构念效度**

- Personal Sensing 综述：https://www.ncbi.nlm.nih.gov/pmc/articles/PMC6902121/
- StudentLife 缺失数据再分析（medRxiv 预印本，2026；样本外压力预测接近随机）
- 数字表型构念审计（ACL 2026 multipsyche workshop）：https://aclanthology.org/2026.multipsyche-1.3.pdf
- SHAP StudentLife 压力预测（IEEE）：https://ieeexplore.ieee.org/abstract/document/11537136

**存储**

- SQLite WAL：https://sqlite.org/wal.html
- Python sqlite3 / aiosqlite 文档；PostgreSQL 数据类型文档

---

