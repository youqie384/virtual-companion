# 部署指南

本指南覆盖三种场景：

1. **本机开发** —— 电脑上跑心智 + MQTT，用 Android 模拟器验证。
2. **真机接入** —— 手机和电脑在同一局域网，手机作为身体接入。
3. **生产部署** —— 把心智放到公网服务器，MQTT 走 TLS + 鉴权，API 走 HTTPS。

---

## 0. 前置要求

| 组件 | 版本 | 用途 |
|---|---|---|
| Python | ≥ 3.11 | 运行心智服务 |
| Docker | 任意较新版本 | 一键启动 MQTT broker（可选，也可直接装 mosquitto） |
| JDK | 17 | 编译 Android App |
| Android SDK | compileSdk 34 | 编译 Android App（Android Studio 自带） |
| protoc | ≥ 3.20（仅修改协议时需要） | 重新生成 Protobuf 代码 |

LLM 接口：任意兼容 OpenAI Chat Completions 格式的服务（OpenAI、自建、第三方中转均可）。**不填 LLM 也能启动**，但对话与记忆抽取能力会退化为纯规则。

---

## 1. 本机开发部署

### 1.1 获取代码并安装依赖

```bash
git clone <你的仓库地址> virtual-companion
cd virtual-companion

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -e ".[dev]"            # 安装 mind 包 + 测试依赖；同时注册 mind / mind-cli 命令
```

> 国内可在 `pip install` 前加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。

### 1.2 配置环境变量

```bash
cp .env.example .env
```

编辑 `.env`，至少填入 LLM 三项才能用上模型能力：

```ini
MIND_LLM_BASE_URL=https://api.openai.com/v1
MIND_LLM_API_KEY=sk-xxxx
MIND_LLM_MODEL=gpt-4o-mini
```

其余项保持默认即可（MQTT 连本机 1883，API 监听 127.0.0.1:8000）。全部变量说明见 [.env.example](../.env.example)。

> `.env` 已被 `.gitignore` 忽略，**切勿提交真实密钥**。

### 1.3 启动 MQTT broker

心智与设备通过 MQTT 通信。三种方式任选其一：

**方式 A：一键脚本（推荐开发用）**

```bash
./deploy/start_broker.sh
```

启动一个只绑 `127.0.0.1:1883`、允许匿名的 mosquitto 容器（`vc-mosquitto`）。**仅供本机开发，严禁暴露公网。**

国内拉取镜像慢可换源：

```bash
MOSQUITTO_IMAGE=docker.m.daocloud.io/library/eclipse-mosquitto:2 ./deploy/start_broker.sh
```

**方式 B：docker compose**

```bash
docker compose -f deploy/docker-compose.dev.yml up -d --build
```

**方式 C：系统 mosquitto（不使用 Docker）**

```bash
sudo apt install mosquitto            # Debian/Ubuntu
mosquitto -c deploy/mosquitto.conf -v
```

验证 broker：`docker logs vc-mosquitto` 或看 mosquitto 输出无报错。

### 1.4 启动心智服务

```bash
./tools/run_mind.sh
# 或等价地：
# python -m mind.app.main
# 或（pip install 后）：mind
```

启动日志出现 `Uvicorn running on http://127.0.0.1:8000` 即成功。新开一个终端验证：

```bash
curl http://127.0.0.1:8000/api/health
# {"status":"ok"}
```

运行时数据（数据库、自动生成的开发令牌）落在 `./data/`：

- `data/mind.db` —— SQLite 数据库（备份它就是备份全部数据）
- `data/dev_token` —— `mind-cli` 调用本地 API 用的令牌（自动生成，权限 0600）

### 1.5 运行测试（可选，验证安装正确）

```bash
pytest          # 应全部通过
```

---

## 2. Android 客户端

### 2.1 编译 APK

用 Android Studio 打开 `android/` 目录，等待 Gradle 同步完成后 `Run ▶` 即可；或命令行：

```bash
cd android
echo "sdk.dir=/path/to/Android/sdk" > local.properties   # 改成你的 SDK 路径
./gradlew assembleDebug
```

产物：`android/app/build/outputs/apk/debug/app-debug.apk`。

> 首次编译需联网下载 Gradle 与依赖；国内可在 `android/gradle.properties` 配置镜像，或使用 Android Studio 内置的镜像设置。

### 2.2 模拟器接入（最简单）

1. 启动 Android 模拟器（Android Studio 的 AVD）。
2. 安装 APK：`adb install app-debug.apk`，或直接 `Run`。
3. App 默认服务端地址为 `http://10.0.2.2:8000`、MQTT 为 `10.0.2.2:1883`（`10.0.2.2` 是模拟器访问宿主电脑的特殊地址），无需修改。
4. 授予特殊权限（见 2.4）。

### 2.3 真机接入（同一局域网）

真机不能用 `10.0.2.2`，需要让手机能访问到电脑。假设电脑局域网 IP 为 `192.168.1.100`：

**电脑侧：**

1. 让 API 监听所有网卡：在 `.env` 设置
   ```ini
   MIND_API_HOST=0.0.0.0
   MIND_PUBLIC_HOST=192.168.1.100
   ```
2. 让 MQTT broker 监听局域网。开发用的 `deploy/mosquitto.conf` 只绑了 `127.0.0.1`，复制一份改一下：
   ```bash
   cp deploy/mosquitto.conf deploy/mosquitto.lan.conf
   # 把 listener 那行改为：listener 1883 0.0.0.0
   ```
   然后用新配置启动：
   ```bash
   docker rm -f vc-mosquitto
   docker run -d --name vc-mosquitto --network host \
     -v "$PWD/deploy/mosquitto.lan.conf:/mosquitto/config/mosquitto.conf:ro" \
     eclipse-mosquitto:2
   ```
   （或 `mosquitto -c deploy/mosquitto.lan.conf -v`）
3. 开放电脑防火墙端口 `1883`（MQTT）和 `8000`（API）。
   **仅限信任的局域网**；该配置为匿名接入，不要暴露到公网。
4. 重启心智服务：`./tools/run_mind.sh`。

**手机侧：**

1. 安装 APK，打开 App →「设置」。
2. 服务端地址改为 `http://192.168.1.100:8000`，MQTT 主机改为 `192.168.1.100`，端口 `1883`，关闭「使用 TLS」。
3. 回到首页进行配对（见 2.5）。

### 2.4 授予权限

App 需要以下权限才能采集事件与执行操作（在系统设置里授予，或用脚本批量授权）：

| 权限 | 用途 | 授予位置 |
|---|---|---|
| 通知使用权 | 读取通知作为事件 | 设置 → 通知 → 设备和应用通知 → 虚拟伴侣 |
| 无障碍服务 | 屏幕读取、`ui.*` 设备操作 | 设置 → 无障碍 → 虚拟伴侣 |
| 使用情况访问 | 前台应用识别 | 设置 → 应用 → 特殊应用访问 → 使用情况访问 |
| 精确闹钟 / 忽略电池优化 | 后台保活与定时 | 按系统提示授予 |

模拟器可一键授权（需 `adb`）：

```bash
./tools/android_setup.sh emulator-5554
```

### 2.5 配对设备

心智服务启动后，在电脑上：

```bash
mind-cli session
```

会输出一个 `token` 和 `session_id`：

```
在 App 输入配对令牌：<token>
再用 `mind-cli confirm <session_id>` 确认
```

1. 打开手机 App，在配对输入框填入 `<token>`。
2. 回到电脑执行：
   ```bash
   mind-cli confirm <session_id>
   ```
3. App 显示配对成功，即可开始对话。

> `mind-cli` 读取 `data/dev_token` 作为本地 API 鉴权；若心智服务没在本机跑，可设置环境变量 `MIND_API=http://<host>:8000` 和 `MIND_DEV_TOKEN=<token>` 远程调用。

---

## 3. 生产部署

把心智放到公网服务器时，**必须**关闭匿名接入并启用加密。下面以 Linux 服务器为例。

### 3.1 MQTT：TLS + 账号密码 + ACL

仓库提供了生产模板 `deploy/mosquitto.prod.conf`（监听 8883，要求证书、密码文件、ACL 文件）。

1. 准备证书（用 Let's Encrypt 或自签），放到服务器 `/etc/mosquitto/certs/`：`ca.crt`、`server.crt`、`server.key`。
2. 生成密码文件：
   ```bash
   mosquitto_passwd -c passwords.txt mind       # 心智服务用
   mosquitto_passwd passwords.txt <device-user>  # 每个设备一个账号，或共用受限账号
   ```
3. 编写 `acl.conf`，按 `account_id` 隔离主题（设备只能读写自己账户的主题）：
   ```
   user mind
   topic readwrite port/v1/#
   user <device-user>
   topic readwrite port/v1/<account_id>/#
   ```
4. 启动：
   ```bash
   docker run -d --name vc-mosquitto --network host --restart unless-stopped \
     -v /etc/mosquitto/certs:/mosquitto/certs:ro \
     -v $PWD/deploy/mosquitto.prod.conf:/mosquitto/config/mosquitto.conf:ro \
     -v $PWD/passwords.txt:/mosquitto/config/passwords.txt:ro \
     -v $PWD/acl.conf:/mosquitto/config/acl.conf:ro \
     -v /var/lib/mosquitto:/mosquitto/data \
     eclipse-mosquitto:2
   ```

心智侧 `.env` 对应配置：

```ini
MIND_MQTT_HOST=<服务器域名或IP>
MIND_MQTT_PORT=8883
MIND_MQTT_TLS=1
MIND_MQTT_USERNAME=mind
MIND_MQTT_PASSWORD=<上面设置的密码>
```

手机 App 的 MQTT 端口设为 `8883`，打开「使用 TLS」。

### 3.2 心智服务：systemd 常驻

创建 `/etc/systemd/system/virtual-companion.service`：

```ini
[Unit]
Description=virtual-companion mind service
After=network.target docker.service

[Service]
Type=simple
User=vc
WorkingDirectory=/opt/virtual-companion
EnvironmentFile=/opt/virtual-companion/.env
ExecStart=/opt/virtual-companion/.venv/bin/python -m mind.app.main
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now virtual-companion
sudo systemctl status virtual-companion
```

### 3.3 API：HTTPS 反向代理

心智的 HTTP API 默认监听 `127.0.0.1:8000`。用 Caddy / Nginx 反代并加 TLS，同时配置 CORS：

**Caddy 示例**（`/etc/caddy/Caddyfile`）：

```
companion.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

**.env 对应：**

```ini
MIND_API_HOST=127.0.0.1
MIND_PUBLIC_HOST=companion.example.com
MIND_CORS_ORIGINS=https://your-web-frontend.example.com
```

### 3.4 防火墙

只开放必要端口：

| 端口 | 协议 | 用途 |
|---|---|---|
| 8883 | TCP | MQTT over TLS（设备接入） |
| 443 | TCP | HTTPS API / WebSocket（配对、对话） |
| 80 | TCP | ACME 证书续期（Caddy 自动管理则可选） |

**绝不**开放匿名的 1883 到公网。

### 3.5 备份与升级

- 数据全部在 `data/mind.db`（单文件 SQLite）。定期备份它即可；备份前建议先停服务或用 `.backup`：
  ```bash
  sqlite3 data/mind.db ".backup mind.db.bak"
  ```
- 升级：`git pull` → `pip install -e .` → 重启服务。数据库迁移在服务启动时自动按 `mind/migrations/` 编号顺序执行。

---

## 4. 常见问题

**Q：真机连不上服务 / 配对失败？**
A：依次检查：①电脑和手机是否同一局域网且能互 ping；②`.env` 是否设了 `MIND_API_HOST=0.0.0.0` 与正确的 `MIND_PUBLIC_HOST`；③MQTT broker 是否监听 `0.0.0.0` 而非 `127.0.0.1`；④电脑防火墙是否放行 1883 / 8000；⑤App 里服务端地址与 MQTT 主机是否填了电脑的局域网 IP。

**Q：对话没有模型回复？**
A：检查 `.env` 的 `MIND_LLM_BASE_URL` / `MIND_LLM_API_KEY` / `MIND_LLM_MODEL` 是否正确，以及服务端能否访问该接口（`curl` 测试）。留空或错误时会退化为无模型响应。

**Q：想换 LLM 提供方？**
A：任何兼容 OpenAI 格式的接口都可以，改 `.env` 里三个 `MIND_LLM_*` 变量后重启即可。embedding 留空则用本地向量，无需额外接口。

**Q：数据存在哪？怎么清空重来？**
A：都在 `data/mind.db`。停止服务后删除该文件与 `data/dev_token`，重启即重新初始化（会丢失所有记忆与配对）。账户注销走 `POST /api/v1/account/delete` 接口，会按设计删除该账户全部数据。

**Q：高权限模式安全吗？**
A：开启后 30 分钟内 `ui.*` 设备操作免确认，但支付类应用、密码框始终被拦截，非 `ui.*` 动作仍需确认；到期自动失效。详见 [docs/technical-design.md](technical-design.md) 的安全相关章节。
