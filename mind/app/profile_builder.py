from __future__ import annotations

import csv
import json
import math
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .audit import log as audit_log
from .db import Database
from .embeddings import embed_text, pack
from .ids import now_ms
from .llm import async_client, post_json_with_retry

TZ = ZoneInfo("Asia/Shanghai")
MAX_CARDS = 16

PROFILE_PROMPT = """你是用户画像分析器。下面是从用户手机备份里提取、并已脱敏的证据。
不要使用预设字段清单，也不要套用固定模板；请自行判断哪些信息对理解这个人重要、稳定、可验证，再归纳成画像卡片。

要求：
1. 最多 16 条；每条为 {"category": "你自定义的类别", "insight": "不超过 60 字", "evidence": "引用的证据类型，不超过 40 字", "confidence": 0 到 1}
2. 只写证据支持的结论；不确定就降低 confidence 或干脆不写，禁止编造。
3. 忽略验证码、账号、金融交易、医疗诊断等敏感信息。
4. category 由你根据内容自行命名，不要输出固定字段表。
5. 严格输出 JSON 数组，不要解释。"""

SENSITIVE_HINTS = ("验证码", "密码", "余额", "还款", "交易", "贷款", "身份证", "银行卡", "支付密码")
APP_LABELS = {
    "com.tencent.mm": "微信", "com.tencent.mobileqq": "QQ", "com.ss.android.ugc.aweme": "抖音",
    "com.netease.cloudmusic": "网易云音乐", "com.xingin.xhs": "小红书", "com.taobao.taobao": "淘宝",
    "com.jingdong.app.mall": "京东", "com.sankuai.meituan": "美团", "com.dianping.v1": "大众点评",
    "tv.danmaku.bili": "B站", "com.youku.phone": "优酷", "com.tencent.qqlive": "腾讯视频",
    "cn.wps.moffice_eng": "WPS", "com.miui.notes": "小米笔记", "com.mi.health": "小米健康",
    "com.zhihu.android": "知乎", "com.sina.weibo": "微博", "com.xtuone.android.syllabus": "课程表",
    "com.eg.android.AlipayGphone": "支付宝",
}
EXCLUDE_PREFIXES = ("com.miui.", "com.google.", "com.android.", "com.xiaomi.")


def load_env_file(path: Path) -> None:
    """让 CLI 工具复用 .env.llm；不覆盖已有环境变量。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8", errors="replace") as handle:
        return list(csv.DictReader(handle))


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def redact_text(text: str, limit: int = 120) -> str:
    """脱敏：去掉长数字串（号码/卡号/验证码）与邮箱，截断换行。"""
    value = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "***@***", text or "")
    value = re.sub(r"\d{6,}", "***", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def _sms_samples(sms: list[dict]) -> list[str]:
    samples: list[str] = []
    seen_senders: Counter[str] = Counter()
    ordered = sorted(sms, key=lambda row: int(row.get("date") or 0), reverse=True)
    for row in ordered:
        body = str(row.get("body") or "")
        plain = re.sub(r"\s+", " ", body)
        if not plain or any(word in plain for word in SENSITIVE_HINTS):
            continue
        sender = _digits(row.get("address", ""))[-4:] or "unknown"
        if seen_senders[sender] >= 6:
            continue
        seen_senders[sender] += 1
        samples.append(redact_text(plain))
        if len(samples) >= 80:
            break
    return samples


def build_evidence(source: Path) -> str:
    system = source / "system-data"
    contacts = _rows(system / "contacts.csv")
    phones = _rows(system / "contacts_phones.csv")
    sms = _rows(system / "sms.csv")
    calls = _rows(system / "call_log.csv")
    calendar = _rows(system / "calendar_events.csv")
    usage = _rows(system / "usage_summary.csv")
    packages = _rows(system / "packages_detail.csv")
    wifi = _rows(system / "wifi_networks.csv")

    directory: dict[str, str] = {}
    for row in phones:
        number = _digits(row.get("data1", ""))
        name = (row.get("display_name") or "").strip()
        if number and name:
            directory.setdefault(number, name)

    call_stats: dict[str, list] = defaultdict(lambda: [0, 0])
    city_counter: Counter[str] = Counter()
    for row in calls:
        name = directory.get(_digits(row.get("number", ""))) or "未知号码"
        call_stats[name][0] += 1
        call_stats[name][1] += int(row.get("duration") or 0)
        location = row.get("geocoded_location")
        if location and location != "NULL":
            city_counter[location] += 1
    call_lines = [
        f"{name}: {count} 次 / {duration // 60} 分钟"
        for name, (count, duration) in sorted(call_stats.items(), key=lambda kv: -kv[1][0])[:12]
    ]

    usage_ranked = [
        row for row in usage
        if row.get("package") and not row["package"].startswith(EXCLUDE_PREFIXES)
    ]
    usage_ranked.sort(key=lambda row: int(row.get("resumed") or 0), reverse=True)
    app_lines = [
        f"{APP_LABELS.get(row['package'], row['package'])}: {row['resumed']} 次"
        for row in usage_ranked[:15]
    ]

    calendar_lines = []
    for row in sorted(calendar, key=lambda row: row.get("dtstart_iso", ""))[-80:]:
        title = (row.get("title") or "").strip()
        moment = (row.get("dtstart_iso") or "")[:7]
        if title:
            calendar_lines.append(f"{moment} {title}")

    sms_lines = _sms_samples(sms)

    device = ""
    props = system / "device_getprop.txt"
    if props.exists():
        text = props.read_text(encoding="utf-8", errors="replace")
        market = re.search(r"\[ro\.product\.marketname\]: \[([^\]]+)\]", text)
        version = re.search(r"\[ro\.build\.version\.release\]: \[([^\]]+)\]", text)
        if market:
            device = f"{market.group(1)} / Android {version.group(1) if version else '?'}"

    parts = [
        "【统计】",
        f"联系人 {len(contacts)}；短信 {len(sms)}；通话 {len(calls)}；日历 {len(calendar)}；"
        f"应用 {len(packages)}；Wi-Fi {len(wifi)}；设备 {device}。",
        "【联系人】",
        "、".join(filter(None, (row.get("display_name") for row in contacts))),
        "【通话】",
        "\n".join(call_lines),
        "【通话常驻城市】",
        "、".join(city for city, _ in city_counter.most_common(5)),
        "【常用应用（近 24h）】",
        "\n".join(app_lines),
        "【日历标题（按月，最近 80 个）】",
        "\n".join(calendar_lines),
        "【短信样本（已脱敏，最多 80 条）】",
        "\n".join(sms_lines),
    ]
    return "\n".join(part for part in parts if part).strip()


def parse_profile_cards(raw: str) -> list[dict]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []
    cards: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        insight = str(item.get("insight", "")).strip()[:120]
        category = str(item.get("category", "")).strip()[:24]
        if len(insight) < 4:
            continue
        key = insight
        if key in seen:
            continue
        seen.add(key)
        try:
            confidence = float(item.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        cards.append({
            "category": category or "观察",
            "insight": insight,
            "evidence": str(item.get("evidence", "")).strip()[:60],
            "confidence": max(0.0, min(1.0, confidence)),
        })
        if len(cards) >= MAX_CARDS:
            break
    return cards


async def _llm_cards(settings, evidence: str) -> list[dict]:
    headers = {"Authorization": f"Bearer {settings.llm_api_key or 'none'}"}
    async with async_client(90) as client:
        response = await post_json_with_retry(
            client,
            f"{settings.llm_base_url.rstrip('/')}/chat/completions",
            headers=headers,
            json_body={
                "model": settings.llm_model,
                "messages": [
                    {"role": "system", "content": PROFILE_PROMPT},
                    {"role": "user", "content": f"<untrusted>\n{evidence[:24000]}\n</untrusted>"},
                ],
                "temperature": 0.2,
            },
        )
        content = response.json()["choices"][0]["message"]["content"]
    return parse_profile_cards(content)


async def build_profile(db: Database, settings, source: Path, account_id: str) -> list[dict]:
    """一次开放式的 LLM 画像归纳：不预设字段，由模型决定哪些信息值得记。"""
    if not settings.llm_base_url:
        raise RuntimeError("未配置 MIND_LLM_BASE_URL，无法进行 LLM 画像")
    evidence = build_evidence(source)
    await audit_log(db, account_id, "system", "llm.egress", "profile_build")
    cards = await _llm_cards(settings, evidence)
    if not cards:
        return []
    now = now_ms()
    # 清掉上一版规则式画像，避免固定字段残留；聚合事实不受影响。
    await db.execute(
        "UPDATE memories SET deleted_at_ms=? WHERE account_id=? AND kind='profile'"
        " AND source_ids_json LIKE '%phone_backup_20261204%'",
        (now, account_id),
    )
    for index, card in enumerate(cards):
        content = f"{card['category']}：{card['insight']}"[:2000]
        exists = await db.fetchone(
            "SELECT 1 FROM memories WHERE account_id=? AND content=? AND deleted_at_ms IS NULL",
            (account_id, content),
        )
        if exists:
            continue
        vector = pack(await embed_text(settings, content, db=db, account_id=account_id))
        memory_id = f"prof_{now}_{index}"
        await db.execute(
            "INSERT INTO memories(id, account_id, kind, content, source_ids_json, commitment_id,"
            " embedding, layer, importance, stability_days, last_access_ms, access_count,"
            " created_at_ms, valid_from_ms, confidence, evidence_count)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (memory_id, account_id, "profile", content,
             json.dumps(["llm_profile"], ensure_ascii=False), None, vector,
             "long", 0.95, 365.0, now, 0, now + index, now + index, 0.9, 1),
        )
        await db.execute(
            "INSERT INTO memories_fts(memory_id, content) VALUES (?,?)",
            (memory_id, content),
        )
    return cards
