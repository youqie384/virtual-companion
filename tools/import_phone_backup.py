#!/usr/bin/env python3
"""把手机备份里的画像数据导入心智库，用于本地实跑。

隐私口径：导入派生事实（含机主姓名、常联系人、活跃时段、设备型号）与聚合统计，
不导入短信正文、原始号码、日历标题、GPS 或照片内容；原始备份保持只读。

用法：
  ../.venv/bin/python tools/import_phone_backup.py --dry-run
  ../.venv/bin/python tools/import_phone_backup.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULT_SOURCE = Path("/home/wsz/hdd/phone-persona-20261204")
DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "mind.db"
TZ = ZoneInfo("Asia/Shanghai")

APP_LABELS = {
    "com.tencent.mm": "微信",
    "com.tencent.mobileqq": "QQ",
    "com.ss.android.ugc.aweme": "抖音",
    "com.netease.cloudmusic": "网易云音乐",
    "com.xingin.xhs": "小红书",
    "com.taobao.taobao": "淘宝",
    "com.jingdong.app.mall": "京东",
    "com.sankuai.meituan": "美团",
    "com.dianping.v1": "大众点评",
    "tv.danmaku.bili": "B站",
    "com.youku.phone": "优酷",
    "com.tencent.qqlive": "腾讯视频",
    "cn.wps.moffice_eng": "WPS",
    "com.miui.notes": "小米笔记",
    "com.mi.health": "小米健康",
    "com.zhihu.android": "知乎",
    "com.sina.weibo": "微博",
    "com.ss.android.lark": "飞书",
    "com.xtuone.android.syllabus": "课程表",
    "com.eg.android.AlipayGphone": "支付宝",
}
# 系统/桌面/助手类计数不构成“偏好”，且工作类应用按备份口径排除。
EXCLUDE_PREFIXES = ("com.miui.", "com.google.", "com.android.", "com.xiaomi.")
EXCLUDE_PACKAGES = {"com.ss.android.lark", "com.miui.home"}

SURNAME = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾萧田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
NAME_RE = re.compile(f"[{SURNAME}][\u4e00-\u9fa5]{{1,2}}")
NAME_STOPWORDS = (
    "警官", "派出所", "队长", "处长", "老师", "师傅", "主任", "书记", "经理", "同学",
    "先生", "女士", "公司", "学院", "大学", "银行", "中心", "支队", "大队", "分局",
    "安防", "技术", "大会", "活动", "通知", "客户", "您好", "尊敬", "先生", "客服",
)


def _rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8", errors="replace") as handle:
        return list(csv.DictReader(handle))


def _local_ms(raw: str) -> int | None:
    try:
        moment = datetime.strptime(raw.strip()[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    except ValueError:
        return None
    return int(moment.timestamp() * 1000)


def _count_media(root: Path) -> tuple[int, int]:
    photos = videos = 0
    photo_ext = {".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif"}
    video_ext = {".mp4", ".mov", ".mkv", ".avi", ".3gp"}
    media = root / "media"
    if not media.exists():
        return 0, 0
    for _, _, files in os.walk(media):
        for name in files:
            suffix = Path(name).suffix.lower()
            if suffix in photo_ext:
                photos += 1
            elif suffix in video_ext:
                videos += 1
    return photos, videos


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _norm_name(value: str) -> str:
    return re.sub(r"\s+", "", value or "")


def _phone_directory(rows: list[dict]) -> dict[str, str]:
    directory: dict[str, str] = {}
    for row in rows:
        number = _digits(row.get("data1", ""))
        name = (row.get("display_name") or "").strip()
        if number and name:
            directory.setdefault(number, name)
    return directory


def build_profile(system: Path, contacts: list[dict], sms: list[dict], calls: list[dict],
                  phones: list[dict]) -> list[tuple[str, str]]:
    """从可访问数据里推导机主画像：姓名、常联系人、城市、活跃时段、设备。"""
    contact_names = {_norm_name(row.get("display_name")) for row in contacts}
    account_texts: list[str] = []
    accounts_path = system / "accounts.txt"
    if accounts_path.exists():
        for line in accounts_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "Account {name=" in line:
                account_texts.append(line)
    sms_texts = [str(row.get("body") or "") for row in sms]

    def collect(texts: list[str]) -> Counter[str]:
        counter: Counter[str] = Counter()
        for text in texts:
            for candidate in NAME_RE.findall(text):
                if _norm_name(candidate) in contact_names:
                    continue
                if any(word in candidate for word in NAME_STOPWORDS):
                    continue
                counter[candidate] += 1
        return counter

    account_names = collect(account_texts)
    sms_names = collect(sms_texts)
    # 机主账号名里的中文姓名权重远高于短信正文；避免把“雷雨”这类高频词当成人名。
    scores = {
        name: account_names.get(name, 0) * 100 + sms_names.get(name, 0)
        for name in set(account_names) | set(sms_names)
    }
    owner_name = None
    if account_names:
        owner_name = max(scores, key=scores.get)
    else:
        fallback = sms_names.most_common(1)
        if fallback and fallback[0][1] >= 20:
            owner_name = fallback[0][0]

    facts: list[tuple[str, str]] = []
    if owner_name:
        facts.append(("profile", f"我的名字是{owner_name}。"))

    directory = _phone_directory(phones)
    interactions: Counter[str] = Counter()
    for row in calls:
        name = directory.get(_digits(row.get("number", "")))
        if name:
            interactions[name] += 1
    for row in sms:
        name = directory.get(_digits(row.get("address", "")))
        if name:
            interactions[name] += 1
    close = [
        f"{name}（{count} 次）"
        for name, count in interactions.most_common(5)
        if _norm_name(name) != _norm_name(owner_name or "")
    ]
    if close:
        facts.append(("profile", "我常联系的人：" + "、".join(close) + "。"))

    city_counter = Counter(
        row.get("geocoded_location") for row in calls
        if row.get("geocoded_location") and row["geocoded_location"] != "NULL"
    )
    if city_counter:
        city = city_counter.most_common(1)[0][0]
        short = city.replace("省", "").replace("市", "")
        facts.append(("profile", f"我常在{short}活动（依据通话定位）。"))

    hours: Counter[int] = Counter()
    for row in sms:
        raw = row.get("date", "")
        if raw.isdigit():
            hours[datetime.fromtimestamp(int(raw) / 1000, tz=TZ).hour] += 1
    if hours:
        total = sum(hours.values())
        peak = hours.most_common(1)[0][0]
        quiet = sum(hours[hour] for hour in range(0, 6)) / total
        facts.append(("profile", f"短信活跃高峰在 {peak} 点，凌晨 0–6 点约占 {quiet:.0%}。"))

    bodies = "\n".join(str(row.get("body") or "") for row in sms)
    if bodies.count("江苏警官学院") >= 2:
        facts.append(("profile", "短信票据里多次出现「江苏警官学院」，可能与学习或培训经历有关。"))

    prop_path = system / "device_getprop.txt"
    if prop_path.exists():
        props = prop_path.read_text(encoding="utf-8", errors="replace")
        market = re.search(r"\[ro\.product\.marketname\]: \[([^\]]+)\]", props)
        model = re.search(r"\[ro\.product\.model\]: \[([^\]]+)\]", props)
        if market and model:
            facts.append(("profile", f"我的手机是 {market.group(1)}（{model.group(1)}）。"))
    return facts


def build_facts(source: Path) -> tuple[list[tuple[str, str]], list[tuple[str, int, dict]]]:
    """返回 (记忆列表, 使用事件列表)。记忆为 (kind, content)。"""
    system = source / "system-data"
    usage = _rows(system / "usage_summary.csv")
    contacts = _rows(system / "contacts.csv")
    sms = _rows(system / "sms.csv")
    calls = _rows(system / "call_log.csv")
    calendar = _rows(system / "calendar_events.csv")
    packages = _rows(system / "packages_detail.csv")
    wifi = _rows(system / "wifi_networks.csv")
    phones = _rows(system / "contacts_phones.csv")

    ranked = [
        row for row in usage
        if row.get("package")
        and row["package"] not in EXCLUDE_PACKAGES
        and not row["package"].startswith(EXCLUDE_PREFIXES)
    ]
    ranked.sort(key=lambda row: int(row.get("resumed") or 0), reverse=True)
    top = "、".join(
        f"{APP_LABELS.get(row['package'], row['package'])} {row['resumed']} 次"
        for row in ranked[:6]
    )
    sms_dates = sorted(row.get("date", "") for row in sms if row.get("date", "").isdigit())
    sms_span = ""
    if sms_dates:
        first = datetime.fromtimestamp(int(sms_dates[0]) / 1000, tz=TZ).strftime("%Y-%m")
        last = datetime.fromtimestamp(int(sms_dates[-1]) / 1000, tz=TZ).strftime("%Y-%m")
        sms_span = f"，覆盖 {first} 至 {last}"
    calendar_starts = sorted(row.get("dtstart_iso", "") for row in calendar if row.get("dtstart_iso"))
    calendar_span = ""
    if calendar_starts:
        calendar_span = f"，跨度 {calendar_starts[0][:7]} 至 {calendar_starts[-1][:7]}"
    photos, videos = _count_media(source)

    facts = build_profile(system, contacts, sms, calls, phones)
    facts.extend([
        ("preference", f"手机使用（近 24 小时）：{top}。"),
        ("fact", f"通讯录 {len(contacts)} 人；短信 {len(sms)} 条、通话 {len(calls)} 次{sms_span}。"),
        ("fact", f"日历里共有 {len(calendar)} 个事件{calendar_span}。"),
        ("fact", f"手机安装了 {len(packages)} 个第三方应用，连接过 {len(wifi)} 个 Wi-Fi 网络。"),
        ("fact", f"相册目录（media）约有 {photos} 张照片、{videos} 个视频。"),
    ])

    events: list[tuple[str, int, dict]] = []
    usage_events = _rows(system / "usage_events.csv")
    started: dict[str, int] = {}
    for row in usage_events:
        ts = _local_ms(row.get("time", ""))
        if ts is None:
            continue
        package = row.get("package") or ""
        if row.get("type") == "ACTIVITY_RESUMED":
            started.setdefault(package, ts)
        elif row.get("type") == "ACTIVITY_PAUSED" and package in started:
            start_ts = started.pop(package)
            duration = max(0, ts - start_ts)
            if duration > 0:
                events.append(("usage.app", start_ts, {"pkg": package, "fg_ms": str(duration), "source": "phone_backup"}))
    events.sort(key=lambda item: item[1])
    return facts, events[-3000:]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--account", default="acc_dev")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    source = Path(args.source)
    if not (source / "system-data").exists():
        raise SystemExit(f"找不到备份目录：{source}")
    facts, events = build_facts(source)
    print(f"准备导入：{len(facts)} 条记忆、{len(events)} 条 usage 事件")
    for kind, content in facts:
        print(f"  [{kind}] {content}")
    if args.dry_run:
        return 0

    connection = sqlite3.connect(args.db, timeout=10)
    connection.execute("PRAGMA busy_timeout=5000")
    now = int(datetime.now(tz=TZ).timestamp() * 1000)
    created = skipped = 0
    try:
        for kind, content in facts:
            exists = connection.execute(
                "SELECT 1 FROM memories WHERE account_id=? AND content=? AND deleted_at_ms IS NULL",
                (args.account, content),
            ).fetchone()
            if exists:
                skipped += 1
                continue
            connection.execute(
                "INSERT INTO memories(id, account_id, kind, content, source_ids_json, commitment_id,"
                " embedding, created_at_ms) VALUES (?,?,?,?,?,?,?,?)",
                (f"memo_{now}_{created}", args.account, kind, content[:2000],
                 '["phone_backup_20261204"]', None, None, now),
            )
            created += 1
        existing_events = connection.execute(
            "SELECT COUNT(*) FROM events WHERE account_id=? AND json_extract(attrs_json,'$.source')='phone_backup'",
            (args.account,),
        ).fetchone()[0]
        event_added = 0
        if existing_events == 0:
            for index, (event_type, ts, attrs) in enumerate(events):
                connection.execute(
                    "INSERT OR IGNORE INTO events(id, account_id, device_id, ts_ms, duration_ms, type,"
                    " attrs_json, confidence, local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (f"pb_{now}_{index}", args.account, "phone_backup", ts,
                     int(attrs.get("fg_ms", "0")), event_type, json.dumps(attrs, ensure_ascii=False),
                     0.9, "phone:backup", "backfill", now),
                )
                event_added += 1
        connection.commit()
    finally:
        connection.close()
    print(f"完成：新增记忆 {created} 条，跳过重复 {skipped} 条，新增事件 {event_added} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
