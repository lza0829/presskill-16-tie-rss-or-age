#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UI 走查专用造数：为 Playwright 浏览器脚本准备单一听法的交叉同分对。

用法：python ui_demo_setup.py rss|started
库由环境变量 PRESSKILL_DB 指定（UI 演示实例 12901 使用 /tmp/pw-demo/presskill.db）。
"""
from __future__ import annotations
import os
import sqlite3
import sys
from pathlib import Path

DB = os.environ.get("PRESSKILL_DB", "/tmp/pw-demo/presskill.db")

RSS_BIG = "对拍-RSS听-大RSS晚启"
RSS_SMALL = "对拍-RSS听-小RSS早启"
START_BIG = "对拍-启动听-大RSS晚启"
START_SMALL = "对拍-启动听-小RSS早启"
ALL = [RSS_BIG, RSS_SMALL, START_BIG, START_SMALL]

PAIRS = {
    "rss": [
        (RSS_BIG, 990, 4200, "2026-12-04T08:30:00Z"),   # RSS 大、启动晚 -> 听 RSS 的首位
        (RSS_SMALL, 990, 2600, "2026-12-04T07:30:00Z"),  # RSS 小、启动早
    ],
    "started": [
        (START_BIG, 995, 4800, "2026-12-04T08:45:00Z"),   # RSS 大、启动晚（听启动时不得越位）
        (START_SMALL, 995, 1900, "2026-12-04T06:45:00Z"),  # 启动早 -> 听启动的首位
    ],
}
MODE = {"rss": "rss", "started": "started_at"}


def main(phase: str) -> int:
    if phase not in PAIRS:
        print(f"未知 phase: {phase}")
        return 2
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        for nm in ALL + ["编译器-甲"]:
            conn.execute("DELETE FROM kill_log WHERE proc_name=?", (nm,))
            conn.execute("DELETE FROM events WHERE detail LIKE ?", (f"%{nm}%",))
        conn.execute(f"DELETE FROM procs WHERE name IN ({','.join('?' * len(ALL))})", ALL)
        conn.execute("UPDATE procs SET alive='是', protected='否' WHERE name='编译器-甲' AND node_id=1")
        for name, score, rss, started in PAIRS[phase]:
            conn.execute(
                "INSERT INTO procs(node_id,name,rss_mb,oom_score,alive,group_id,protected,started_at) "
                "VALUES (1,?,?,?, '是', 1, '否', ?)",
                (name, rss, score, started),
            )
        conn.execute(
            "UPDATE rules SET sort_key='oom_score', tie_break=?, allow_kill='是', "
            "throttle_only='否', frozen='否' WHERE id=1",
            (MODE[phase],),
        )
        conn.execute("UPDATE nodes SET active='否'")
        conn.execute("UPDATE nodes SET active='是' WHERE id=1")
        conn.commit()
        rows = conn.execute(
            "SELECT name, oom_score, rss_mb, started_at FROM procs WHERE name IN (?,?) ORDER BY id",
            tuple(n for n, *_ in PAIRS[phase]),
        ).fetchall()
        print(f"ui_demo_setup[{phase}] OK db={DB}")
        for r in rows:
            print("  ", tuple(r))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "rss"))
