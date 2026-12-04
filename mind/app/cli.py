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
        else:
            result = None
        print(json.dumps(result, ensure_ascii=False, indent=2))

    asyncio.run(run())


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
    rename = sub.add_parser("rename", help="给处境命名")
    rename.add_argument("situation_id")
    rename.add_argument("label")
    args = parser.parse_args()

    if args.cmd in {"intent", "policy", "discovery", "evaluation"}:
        _local(args.cmd)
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
