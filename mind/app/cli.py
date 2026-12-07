from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

import httpx

from .config import DEFAULT_DATA, load_settings


def _base() -> str:
    return os.environ.get("MIND_API", "http://127.0.0.1:8000")


def _read_token() -> str:
    token = os.environ.get("MIND_DEV_TOKEN")
    if token:
        return token
    path = Path(os.environ.get("MIND_DEV_TOKEN_FILE", str(DEFAULT_DATA / "dev_token")))
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    raise SystemExit("未找到用户令牌：请设置 MIND_DEV_TOKEN 或先启动 mind 服务生成 dev_token 文件")


def _headers() -> dict:
    return {"Authorization": f"Bearer {_read_token()}"}


async def _local_runtime():
    from . import pairing
    from .runtime import Runtime

    settings = load_settings()
    runtime = Runtime(settings)
    await runtime.db.init()
    runtime.account_id = await pairing.ensure_dev_account(runtime.db, settings.tz)
    rows = await runtime.db.fetchall(
        "SELECT signal_id, signature_json FROM signal_weights WHERE account_id=? AND status='active'",
        (runtime.account_id,),
    )
    runtime.features.load_discovered(rows)
    await runtime.situations.ensure_default(runtime.account_id, runtime.features.version)
    return runtime


def _local(cmd: str) -> None:
    async def run() -> None:
        runtime = await _local_runtime()
        if cmd == "intent":
            result = await runtime.force_intent(runtime.account_id)
        elif cmd == "discovery":
            result = await runtime.run_discovery_now()
        elif cmd == "policy":
            result = await runtime.run_policy_once()
        elif cmd == "evaluation":
            result = await runtime.evaluation.run(runtime.account_id)
        elif cmd == "consolidate":
            result = await runtime.memory.consolidate_all()
        else:
            result = None
        print(json.dumps(result, ensure_ascii=False, indent=2))

    asyncio.run(run())


def _ui_text(action: str, payload: dict) -> str:
    if action == "ui.open_app":
        return f"打开应用：{payload.get('package', '')}"
    if action == "ui.tap_text":
        return f"点击「{payload.get('text', '')}」"
    if action == "ui.input_text":
        return f"输入文字：{payload.get('text', '')}"
    if action == "ui.swipe":
        return f"滑动：{payload.get('direction', '')}"
    if action == "ui.global":
        return f"系统操作：{payload.get('name', '')}"
    if action == "ui.read_screen":
        return "读取当前屏幕"
    return action


async def _create_act(args) -> None:
    from .policy import SUPPORTED_DRAFT_ACTIONS, validate_ui_payload

    runtime = await _local_runtime()
    if args.action not in SUPPORTED_DRAFT_ACTIONS:
        raise SystemExit(f"不支持的动作：{args.action}")
    payload = json.loads(args.payload or "{}")
    error = validate_ui_payload(args.action, payload)
    if error:
        raise SystemExit(f"参数校验失败：{error}")
    device = await runtime.db.fetchone(
        "SELECT id FROM devices WHERE account_id=? ORDER BY created_at_ms DESC LIMIT 1",
        (runtime.account_id,),
    )
    if not device:
        raise SystemExit("没有已配对设备")
    draft = await runtime.policy.create_act_draft(
        runtime.account_id, device["id"], args.action, payload, _ui_text(args.action, payload)
    )
    print(json.dumps(draft, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="心智服务运维命令（本地命令直接读写服务端数据库）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("session", help="创建配对会话并打印配对码")
    confirm = sub.add_parser("confirm", help="确认一个配对会话")
    confirm.add_argument("session_id")
    sub.add_parser("status", help="查看设备与状态")
    sub.add_parser("budget", help="查看当日预算")
    sub.add_parser("intent", help="本地强制生成一条意图（调试）")
    sub.add_parser("policy", help="本地立即运行一次开口决策")
    sub.add_parser("discovery", help="本地立即运行信号发现")
    sub.add_parser("evaluation", help="本地立即运行一次评测")
    sub.add_parser("consolidate", help="本地立即运行一次记忆巩固（合并/晋升/遗忘）")
    act = sub.add_parser("act", help="创建设备操作草稿（调试）")
    act.add_argument("--action", required=True, help="例如 ui.open_app / ui.tap_text")
    act.add_argument("--payload", default="{}", help="JSON 参数，例如 {\"package\":\"com.android.settings\"}")
    rename = sub.add_parser("rename", help="给处境命名")
    rename.add_argument("situation_id")
    rename.add_argument("label")
    args = parser.parse_args()

    if args.cmd in {"intent", "policy", "discovery", "evaluation", "consolidate"}:
        _local(args.cmd)
        return
    if args.cmd == "act":
        asyncio.run(_create_act(args))
        return

    with httpx.Client(base_url=_base(), headers=_headers(), timeout=30) as client:
        if args.cmd == "session":
            data = client.post("/api/v1/pairing/session").json()
            print(json.dumps(data, ensure_ascii=False, indent=2))
            print(f"\n在 App 输入配对令牌：{data['token']}\n再用 `mind-cli confirm {data['session_id']}` 确认")
        elif args.cmd == "confirm":
            print(client.post("/api/v1/pairing/confirm", json={"session_id": args.session_id}).json())
        elif args.cmd == "status":
            print(json.dumps(client.get("/api/v1/status").json(), ensure_ascii=False, indent=2))
        elif args.cmd == "budget":
            print(json.dumps(client.get("/api/v1/budget").json(), ensure_ascii=False, indent=2))
        elif args.cmd == "rename":
            print(client.post(f"/api/v1/situations/{args.situation_id}/rename",
                              json={"label": args.label}).json())


if __name__ == "__main__":
    main()
