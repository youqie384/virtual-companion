#!/usr/bin/env python3
"""调用 LLM 从手机备份里开放式归纳用户画像（不预设字段）。

用法：
  ../.venv/bin/python tools/build_profile.py
  ../.venv/bin/python tools/build_profile.py --evidence-out /tmp/evidence.txt
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mind.app.config import load_settings  # noqa: E402
from mind.app.db import Database  # noqa: E402
from mind.app.profile_builder import build_evidence, build_profile, load_env_file  # noqa: E402

DEFAULT_SOURCE = os.environ.get("PHONE_BACKUP_DIR", "")
DEFAULT_DB = ROOT / "data" / "mind.db"


async def run(args) -> int:
    if not args.source:
        raise SystemExit("请通过 --source 或 PHONE_BACKUP_DIR 指定手机备份目录")
    source = Path(args.source)
    if not (source / "system-data").exists():
        raise SystemExit(f"找不到备份目录：{source}")
    if args.evidence_out:
        Path(args.evidence_out).write_text(build_evidence(source), encoding="utf-8")
        print(f"证据包已写出：{args.evidence_out}")
        return 0
    load_env_file(ROOT / ".env.llm")
    settings = load_settings()
    if not settings.llm_base_url:
        raise SystemExit("未配置 MIND_LLM_BASE_URL，无法生成画像")
    db = Database(Path(args.db))
    await db.init()
    cards = await build_profile(db, settings, source, args.account)
    print(f"LLM 画像：{len(cards)} 条")
    for card in cards:
        print(f"  [{card['category']}] {card['insight']}（置信度 {card['confidence']:.2f}）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--account", default="acc_dev")
    parser.add_argument("--evidence-out", default="")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
