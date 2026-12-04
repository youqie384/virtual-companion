from __future__ import annotations

import argparse
import json
import os

import httpx


def _base() -> str:
    return os.environ.get("MIND_API", "http://127.0.0.1:8000")


def _headers(user: bool = True) -> dict:
    token = os.environ.get("MIND_DEV_TOKEN", "dev-user-token")
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    parser = argparse.ArgumentParser(description="心智服务运维命令（开发期）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("session", help="创建配对会话并打印配对码")
    confirm = sub.add_parser("confirm", help="确认一个配对会话")
    confirm.add_argument("session_id")
    sub.add_parser("status", help="查看设备与状态")
    sub.add_parser("budget", help="查看当日预算")
    sub.add_parser("intent", help="强制生成一条意图（演示用）")
    sub.add_parser("discovery", help="立即运行信号发现")
    rename = sub.add_parser("rename", help="给处境命名")
    rename.add_argument("situation_id")
    rename.add_argument("label")
    args = parser.parse_args()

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
        elif args.cmd == "intent":
            print(json.dumps(client.post("/api/v1/dev/intent").json(), ensure_ascii=False, indent=2))
        elif args.cmd == "discovery":
            print(json.dumps(client.post("/api/v1/dev/discovery").json(), ensure_ascii=False, indent=2))
        elif args.cmd == "rename":
            print(client.post(f"/api/v1/situations/{args.situation_id}/rename",
                              json={"label": args.label}).json())


if __name__ == "__main__":
    main()
