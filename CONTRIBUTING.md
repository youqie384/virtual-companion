# 贡献指南（二次开发）

感谢参与 `virtual-companion` 的开发！本文说明如何搭建开发环境、运行测试、修改协议与数据库，以及提交改动时需要遵守的约束。

---

## 1. 开发环境

```bash
git clone <你的 fork 或仓库地址> virtual-companion
cd virtual-companion

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"        # 注册 mind / mind-cli，并安装 pytest
```

LLM 与 MQTT 的本地配置见 [docs/deployment.md](docs/deployment.md)。

> Android 侧用 Android Studio 打开 `android/` 目录即可；命令行构建见部署指南。

---

## 2. 运行测试

```bash
pytest              # 运行全部测试（位于 mind/tests/）
pytest -q           # 简洁输出
pytest mind/tests/test_mind.py::某测试名 -v   # 跑单个测试
```

测试默认使用 `pytest.ini` 的配置（`asyncio_mode=auto`，`pythonpath=.`）。

**硬性要求：新增功能必须配套 pytest 用例**，保证回归覆盖。提交前请确保 `pytest` 全绿。

---

## 3. 项目布局速查

| 路径 | 说明 | 改动时注意 |
|---|---|---|
| `proto/port/v1/envelope.proto` | 端口协议唯一真源 | 改协议须重新生成两侧代码（见下） |
| `mind/app/proto/` | 生成的 Python Protobuf | **勿手改**，由 `tools/gen_proto.sh` 生成 |
| `android/.../port/v1/` | 生成的 Java Protobuf | **勿手改**，同上 |
| `mind/migrations/` | SQLite 迁移脚本 | 新增用下一个编号，启动时自动顺序执行 |
| `mind/app/*.py` | 心智各业务模块 | 遵循设计文档与下方编码约束 |
| `mind/tests/test_mind.py` | 后端测试 | 新增功能同步加用例 |
| `android/app/src/main/...` | Android 身体 | Kotlin + Jetpack Compose |
| `deploy/` | MQTT broker 部署模板 | 生产配置务必关匿名、开 TLS |
| `tools/` | 运维/开发脚本 | — |

架构与模块职责详见 [docs/technical-design.md](docs/technical-design.md)。

---

## 4. 修改端口协议

端口协议（`port.v1`）是心智与设备之间唯一的耦合面，修改需同步两侧生成代码。

1. 安装 `protoc`（≥ 3.20）：
   ```bash
   sudo apt install protobuf-compiler     # Debian/Ubuntu
   # macOS: brew install protobuf
   ```
2. 编辑 `proto/port/v1/envelope.proto`。
3. 运行生成脚本：
   ```bash
   ./tools/gen_proto.sh
   ```
   会同时刷新 `mind/app/proto/port/v1/envelope_pb2.py` 与 `android/app/src/main/java/com/vc/companion/port/v1/*.java`。
4. 心智与 Android 两侧都要适配新字段后再提交。

> `tools/gen_proto.sh` 会自动寻找 `protoc`：环境变量 `PROTOC` → 系统 `protoc` → 仓库内 `.toolchain/protoc.bin`。

---

## 5. 数据库迁移

- 迁移文件放在 `mind/migrations/`，文件名形如 `014_xxx.sql`，编号递增。
- 迁移在服务启动时自动按编号顺序执行（幂等：已执行的会跳过）。
- 迁移只做**向前**变更；不写回滚脚本。破坏性变更请在迁移内显式处理旧数据。

---

## 6. 编码约束（硬性）

以下约束来自项目设计与历史教训，改动时必须遵守：

1. **遵循设计文档**：所有功能实现遵循 [docs/technical-design.md](docs/technical-design.md) 的端口协议、数据模型与三层职责划分；偏离需在 PR 说明理由。
2. **多租户隔离**：所有数据读写的 SQL 必须携带 `account_id` 条件，避免跨账户数据污染。新增表默认包含 `account_id` 列。
3. **ACT 草稿状态机**：设备操作草稿投递后必须保持 `pending`（仅记录 `sent_at` / `retry_count`），**禁止直接置为 `sent`**——否则确认接口 404 且会重复推送。
4. **高权限模式边界**：高权限模式仅对 `ui.*` 设备操作免确认，提醒/承诺类动作仍需确认；支付类应用与密码框始终拦截；默认开启后 30 分钟自动失效。
5. **测试覆盖**：新增功能必须配套 pytest 用例。
6. **注入防护缺口（待补）**：设计文档要求外部不可信文本用 `<untrusted>...</untrusted>` 包裹注入防护，当前代码尚未完整实现，接入相关外部内容时需补充。
7. **审计日志**：向量 embedding 调用、记忆内容出机等敏感操作应有审计记录；新增出机链路时同步加审计。
8. **画像生成**：不要用预设固定字段，应基于可访问的用户数据由模型主动发掘、归纳、判断信息类别，每条带置信度与证据。
9. **画像常驻上下文**：画像条目需常驻对话上下文，避免向量检索未命中导致模型“失忆”。
10. **不提交密钥与个人数据**：`.env`、`data/`（含 `mind.db`、`dev_token`）、`android/local.properties` 均已被 `.gitignore` 忽略；提交前用 `git status` 确认没有误带。

---

## 7. 提交 Pull Request

1. Fork 仓库，从 `main` 切出功能分支：`git checkout -b feat/你的功能`。
2. 完成改动，确保 `pytest` 通过；新增功能带测试。
3. 提交信息尽量清晰，推荐格式：
   ```
   <类型>: <简短描述>

   可选的更详细说明：为什么这么做、影响了哪些模块。
   ```
   类型参考：`feat` / `fix` / `refactor` / `docs` / `test` / `chore`。
4. 推送并发起 PR，描述中说明：
   - 做了什么、为什么；
   - 是否涉及协议 / 数据库迁移 / 配置项变更；
   - 测试情况。
5. 等待评审；评审通过后合入 `main`。

---

## 8. 问题与讨论

- 发现 Bug 或有功能建议，欢迎提 Issue，尽量附上复现步骤与环境信息。
- 重大架构变更建议先参考 [docs/technical-design.md](docs/technical-design.md) 并在 Issue 中讨论后再动手。
