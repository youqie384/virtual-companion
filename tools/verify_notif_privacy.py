#!/usr/bin/env python3
"""HIGH-1 行为验证：notif 探针关闭后零上报，开关打开时同一注入路径必须产生事件。

做法：在模拟器上通过 adb 注入一条系统通知，然后读取服务端 mind.db 中
`notif.meta` 事件的增量条数，形成“开=有、关=无”的正向/负向对照。

依赖：
  - 心智服务运行中（默认 /home/wsz/Desktop/trea/virtual-companion/data/mind.db）
  - App 已配对，通知使用权已开启，当前停在状态页可滚动到探针列表
  - adb 可执行；模拟器 adb 为 root 时自动用 `su 2000` 以 shell 身份发通知

用法：
  ../.venv/bin/python tools/verify_notif_privacy.py
  ../.venv/bin/python tools/verify_notif_privacy.py --serial emulator-5554 --wait 45
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "mind.db"
UI_PATH = "/sdcard/notif_privacy.xml"


class Adb:
    def __init__(self, serial: str, binary: str = "adb"):
        self.serial = serial
        self.binary = binary
        self.is_root = "uid=0" in self.shell(["id"], check=False)

    def shell(self, args: list[str], check: bool = True) -> str:
        result = subprocess.run(
            [self.binary, "-s", self.serial, "shell", *args],
            capture_output=True, text=True, timeout=60,
        )
        if check and result.returncode != 0:
            raise RuntimeError(f"adb shell {' '.join(args)} 失败: {result.stderr.strip()}")
        return result.stdout

    def tap(self, x: int, y: int) -> None:
        self.shell(["input", "tap", str(x), str(y)])

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.shell(["input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms)])

    def dump(self) -> ET.Element:
        self.shell(["uiautomator", "dump", UI_PATH])
        xml = self.shell(["cat", UI_PATH])
        return ET.fromstring(xml)

    def post_notification(self, title: str, tag: str, text: str) -> None:
        args = ["cmd", "notification", "post", "-S", "bigtext", "-t", title, tag, text]
        if self.is_root:
            args = ["su", "2000", *args]
        self.shell(args)

    def start_app(self, package: str) -> None:
        self.shell(["am", "start", "-n", f"{package}/.MainActivity"])
        time.sleep(1.5)


def bounds(node: ET.Element) -> tuple[int, int, int, int]:
    raw = node.get("bounds", "[0,0][0,0]")[1:-1]
    top_left, bottom_right = raw.split("][")
    left, top = (int(value) for value in top_left.split(","))
    right, bottom = (int(value) for value in bottom_right.split(","))
    return left, top, right, bottom


def find_text(root: ET.Element, text: str, contains: bool = False) -> ET.Element | None:
    for node in root.iter("node"):
        value = node.get("text") or ""
        if (text in value) if contains else (value == text):
            return node
    return None


def notif_switch(root: ET.Element) -> ET.Element | None:
    label = find_text(root, "notif.meta")
    if label is None:
        return None
    left, top, right, bottom = bounds(label)
    center_y = (top + bottom) // 2
    for node in root.iter("node"):
        if node.get("checkable") != "true" or node.get("clickable") != "true":
            continue
        _, n_top, _, n_bottom = bounds(node)
        if n_top <= center_y <= n_bottom:
            return node
    return None


def open_probe_list(adb: Adb) -> ET.Element:
    adb.start_app("com.vc.companion")
    status = None
    for _ in range(3):
        root = adb.dump()
        status = find_text(root, "状态")
        if status is not None:
            break
        time.sleep(1.0)
    if status is None:
        raise RuntimeError("找不到底部“状态”标签，App 可能未进入主界面")
    left, top, right, bottom = bounds(status)
    adb.tap((left + right) // 2, (top + bottom) // 2)
    time.sleep(1.2)

    root = adb.dump()
    for _ in range(6):
        if find_text(root, "notif.meta") is not None:
            return root
        adb.swipe(540, 1500, 540, 600)
        time.sleep(0.8)
        root = adb.dump()
    raise RuntimeError("滚动后仍找不到 notif.meta 探针行；请确认服务已启动且探针已注册")


def set_notif_enabled(adb: Adb, enabled: bool) -> ET.Element:
    root = open_probe_list(adb)
    switch = notif_switch(root)
    if switch is None:
        raise RuntimeError("找不到 notif 探针的开关")
    if (switch.get("checked") == "true") != enabled:
        left, top, right, bottom = bounds(switch)
        adb.tap((left + right) // 2, (top + bottom) // 2)
        time.sleep(1.2)
        root = open_probe_list(adb)
        switch = notif_switch(root)
        if switch is None or (switch.get("checked") == "true") != enabled:
            raise RuntimeError(f"切换 notif 开关失败（目标 enabled={enabled}）")
    return root


def count_notif_events(db_path: Path, since_ms: int) -> int:
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT COUNT(*) FROM events WHERE type='notif.meta' AND ingested_at_ms>=?",
            (since_ms,),
        ).fetchone()
        return int(row[0])
    finally:
        connection.close()


def wait_events(db_path: Path, since_ms: int, target: int, timeout_s: int) -> int:
    deadline = time.time() + timeout_s
    count = 0
    while time.time() < deadline:
        count = count_notif_events(db_path, since_ms)
        if (target > 0 and count >= target) or (target == 0 and count == 0 and time.time() > deadline - 1):
            return count
        time.sleep(1.0)
    return count


def resolve_adb(binary: str) -> str:
    if shutil.which(binary):
        return binary
    for candidate in (
        "/home/wsz/Android/sdk/platform-tools/adb",
        str(Path.home() / "Android" / "Sdk" / "platform-tools" / "adb"),
    ):
        if Path(candidate).exists():
            return candidate
    raise SystemExit(f"找不到 adb：{binary}（可用 --adb 指定完整路径）")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", default="emulator-5554")
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--package", default="com.vc.companion")
    parser.add_argument("--wait", type=int, default=45, help="等待事件上行的秒数（覆盖 15s flush）")
    args = parser.parse_args()

    adb = Adb(args.serial, resolve_adb(args.adb))
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"FAIL: 找不到数据库 {db_path}")
        return 1

    failures: list[str] = []
    try:
        print("[1/4] 打开 notif 探针")
        set_notif_enabled(adb, True)

        print("[2/4] 正向对照：开关打开时注入通知，应产生 notif.meta")
        start = int(time.time() * 1000)
        adb.post_notification("PrivacyProbe", "privacy-on", "positive control")
        positive = wait_events(db_path, start, 1, args.wait)
        print(f"      正向上报 {positive} 条")
        if positive < 1:
            failures.append("正向对照失败：开关打开时注入通知没有产生 notif.meta")
        time.sleep(3)

        print("[3/4] 关闭 notif 探针")
        root = set_notif_enabled(adb, False)
        state = find_text(root, "已关闭", contains=True)
        if state is None:
            failures.append("状态页未显示“已关闭”")

        print(f"[4/4] 负向对照：关闭后注入通知，{args.wait}s 内应为 0 条")
        start = int(time.time() * 1000)
        adb.post_notification("PrivacyProbeOff", "privacy-off", "negative control")
        negative = wait_events(db_path, start, 0, args.wait)
        print(f"      关闭后上报 {negative} 条")
        if negative != 0:
            failures.append(f"负向对照失败：关闭 notif 后仍上报 {negative} 条")
    except Exception as exc:  # noqa: BLE001 - 脚本要把失败原因完整带给使用者
        failures.append(str(exc))
    finally:
        try:
            set_notif_enabled(adb, True)
        except Exception:
            pass

    if failures:
        print("\nFAIL")
        for item in failures:
            print(f" - {item}")
        return 1
    print("\nPASS: notif 开关行为符合预期（开=有事件，关=零上报）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
