# virtual-companion

> 一个心智集中、身体分布式的主动式虚拟伴侣系统：一个“她”，多具身体。

`virtual-companion` 把“人格 / 记忆 / 处境 / 决策”集中在一台电脑（或服务器）上运行的**心智服务**里，把手机作为**第一具身体**负责采集事件与执行意图，二者通过稳定的**端口协议**（MQTT + Protobuf）通信。新设备只要实现协议，无需改动心智即可接入。

- 🧠 **心智服务**（Python / FastAPI）：对话、长期记忆、处境识别、信号发现、开口策略、设备操作草稿、评测与可回滚学习。
- 📱 **Android 身体**（Kotlin / Jetpack Compose）：通知 / 使用情况 / 无障碍 / 环境等探针采集，对话 UI，设备操作执行，配对与鉴权。
- 🔌 **端口协议**（`port.v1`，Protobuf）：心智与设备之间唯一的耦合面，上报事件、下发意图、能力协商。
- 🗄️ 单文件 SQLite（含 FTS5 混合检索），无需外部数据库即可运行；可选接入任意兼容 OpenAI 格式的 LLM 与 embedding 接口。

完整架构与设计决策见 [docs/technical-design.md](docs/technical-design.md)。

---

## 架构速览

```
   Android 手机（身体）                电脑 / 服务器（心智）
 ┌──────────────────────┐           ┌──────────────────────────────────┐
 │ 探针采集 → 事件结构化 │  Upstream  │ ingest → world-model → situation │
 │  通知/使用/无障碍/环境 │ ─────────► │    → policy → outbox → 意图下发   │
 │                      │           │                                  │
 │ 对话 UI / 执行意图     │ ◄──────── │ dialogue ◄──► memory / profile   │
 │  (Downstream 意图)     │ Downstream│  learning · evaluation · audit   │
 └──────────┬───────────┘           └───────────────┬──────────────────┘
            │  MQTT (Protobuf, port.v1)             │
            └───────────────────────────────────────┘
                    配对与控制走 HTTP/WebSocket
```

三层职责：**心智层**做判断、**端口层**做鉴权与封装、**身体层**做采集与执行。设备不直连数据库、不直连 LLM、不互相通信。

---

## 功能特性

- 主动对话：基于处境与信号权重的开口策略，带评测闸值与衰减，可解释、可回滚。
- 长期记忆：艾宾浩斯衰减、使用强化、睡眠巩固、主动遗忘、事实冲突校验、FTS5 + 向量混合检索。
- 用户画像：从可访问数据（联系人 / 通话 / 常用应用 / 日历 / 脱敏短信样本等）由模型开放式归纳，每条带置信度与证据。
- 设备操作：通过无障碍执行 `ui.open_app / ui.tap_text / ui.input_text / ui.swipe / ui.global / ui.read_screen`，草稿需确认；支持 30 分钟有效高权限模式（仅对 `ui.*` 免确认，支付类应用与密码框始终拦截）。
- 多租户预留：所有数据读写携带 `account_id`，可平滑迁云。
- 可审计、可遗忘：账户注销即全删。

---

## 快速开始

> 完整步骤（含真机、生产环境）见 [docs/deployment.md](docs/deployment.md)。下面是“电脑上跑起来 + 模拟器连上”的最短路径。

### 1. 启动心智服务（电脑端）

需要 Python ≥ 3.11 与 Docker（用于跑一个本地 MQTT broker）。

```bash
git clone <你的仓库地址> virtual-companion
cd virtual-companion

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# 编辑 .env，至少填入 MIND_LLM_BASE_URL / MIND_LLM_API_KEY / MIND_LLM_MODEL
# （不填也能启动，但对话与记忆能力会退化）

# 启动本地 MQTT broker（仅绑 127.0.0.1，匿名，仅供开发）
./deploy/start_broker.sh

# 启动心智服务
./tools/run_mind.sh
# 或：python -m mind.app.main
```

验证：`curl http://127.0.0.1:8000/api/health` 应返回 `{"status":"ok"}`。

### 2. 构建并安装 Android App

需要 JDK 17 + Android SDK（Android Studio 自带）。首次用 Android Studio 打开 `android/` 目录同步 Gradle，或命令行：

```bash
cd android
echo "sdk.dir=/path/to/Android/sdk" > local.properties   # 改成你的 SDK 路径
./gradlew assembleDebug
# 产物：android/app/build/outputs/apk/debug/app-debug.apk
```

模拟器安装后，App 默认连 `http://10.0.2.2:8000`（模拟器访问宿主的地址）。真机请在 App「设置」里把服务端地址改成电脑的局域网 IP。

### 3. 配对

在电脑上生成配对令牌：

```bash
mind-cli session
# 输出 token，并提示：在 App 输入配对令牌，再执行 confirm
```

在手机 App 中输入令牌，然后在电脑上确认：

```bash
mind-cli confirm <session_id>
```

配对成功后即可在 App 里对话；授予通知监听 / 无障碍 / 使用情况权限后，心智会开始收到事件并主动开口。

---

## 目录结构

```
virtual-companion/
├── mind/                     # 心智服务（Python）
│   ├── app/                  #   FastAPI 应用与各业务模块
│   │   ├── main.py           #     入口（uvicorn 启动）
│   │   ├── api.py            #     HTTP/WebSocket 路由
│   │   ├── config.py         #     环境变量配置（见 .env.example）
│   │   ├── runtime.py        #     各模块装配与生命周期
│   │   ├── dialogue.py       #     对话
│   │   ├── memory.py         #     长期记忆（衰减/巩固/检索/冲突）
│   │   ├── profile_builder.py#     用户画像归纳
│   │   ├── policy.py         #     开口策略与设备操作草稿
│   │   ├── pairing.py        #     配对与鉴权
│   │   └── ...
│   ├── migrations/           #   SQLite 迁移脚本（按编号顺序执行）
│   ├── proto/                #   生成的 Python Protobuf 代码（勿手改）
│   └── tests/                #   pytest 测试
├── android/                  # Android 身体（Kotlin / Compose）
│   └── app/src/main/java/com/vc/companion/
│       ├── core/             #   API 客户端、加密设置存储
│       ├── port/             #   MQTT 端口 + 生成的 Java Protobuf
│       ├── sensors/          #   通知监听、无障碍等采集器
│       ├── probe/            #   探针注册表与各探针
│       ├── executor/         #   意图执行（含 ui.* 设备操作）
│       └── ui/               #   Compose 界面
├── proto/port/v1/envelope.proto   # 端口协议唯一真源
├── deploy/                   # MQTT broker 部署（开发 / 生产模板）
├── tools/                    # 运维与开发脚本（启动、生成代码、假设备等）
├── docs/                     # 设计文档与部署 / 开发指南
├── pyproject.toml            # Python 包与依赖
└── .env.example              # 环境变量模板
```

---

## 配置

所有运行时配置通过环境变量，模板与说明见 [.env.example](.env.example)。常用项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `MIND_LLM_BASE_URL` / `MIND_LLM_API_KEY` / `MIND_LLM_MODEL` | — | 兼容 OpenAI 格式的 LLM；留空则不调用外部模型 |
| `MIND_MQTT_HOST` / `MIND_MQTT_PORT` | `127.0.0.1` / `1883` | MQTT broker 地址 |
| `MIND_API_HOST` / `MIND_API_PORT` | `127.0.0.1` / `8000` | HTTP API 监听地址 |
| `MIND_PUBLIC_HOST` | `10.0.2.2` | 下发给设备的服务端地址（真机改为局域网 IP） |
| `MIND_REQUIRE_DEVICE_CREDENTIAL` | `1` | 设备接入是否需要凭据（生产保持 1） |
| `MIND_TZ` | `Asia/Shanghai` | 时区 |

---

## 文档

- [docs/technical-design.md](docs/technical-design.md) — 终态架构、ADR、端口协议、数据模型。
- [docs/deployment.md](docs/deployment.md) — 服务端 / Android / 真机 / 生产环境的完整部署指南。
- [CONTRIBUTING.md](CONTRIBUTING.md) — 二次开发：环境搭建、测试、协议生成、编码规范。
- [.env.example](.env.example) — 全部环境变量说明。

---

## 开发与测试

```bash
pip install -e ".[dev]"
pytest          # 运行全部测试
```

二次开发细节见 [CONTRIBUTING.md](CONTRIBUTING.md)。修改端口协议请编辑 `proto/` 并运行 `tools/gen_proto.sh`（需安装 `protoc`）。

---

## 许可证

[MIT](LICENSE) © 2026 virtual-companion contributors
