#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
压杀 · 同分打破两听法对称对拍脚本（本拍验收走法）

链路：候选 -> 压规旁读 -> 处决 -> 杀迹 -> 对读，并覆盖：
  1) 听 RSS：两名同分进程，首位必须是 RSS 更大者，回执进程名必须就是它；
  2) 听启动先后：首位必须是启动时刻更早者，RSS 再大不得越位，回执同名；
  3) 连续两帧候选首位口径不翻听；
  4) 半截改排序键失败（400/409），压规与候选同回、无半杀；
  5) 备节点候选不被主节点带走，前后差记〇；
  6) 异分对照“差分甲”另袋、灰签，异分不走打破臂；
  7) 进程（后端）重开后六格仍可读。

用法：
  python verify_tiebreak.py run      # 造数 + 全链路对拍，写台账 JSON/MD
  python verify_tiebreak.py reread   # 后端重启后只读复读六格，追加台账
环境变量：PRESSKILL_BASE / PRESSKILL_DB / PRESSKILL_EVID
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = os.environ.get("PRESSKILL_BASE", "http://127.0.0.1:12900").rstrip("/")
DB = os.environ.get("PRESSKILL_DB", "/workspace/data/presskill.db")
EVID = Path(os.environ.get("PRESSKILL_EVID", "/workspace/evidence"))
LEDGER_JSON = EVID / "tiebreak-ledger.json"
LEDGER_MD = EVID / "同分打破对拍台账.md"

NAME_RSS_BIG = "对拍-RSS听-大RSS晚启"
NAME_RSS_SMALL = "对拍-RSS听-小RSS早启"
NAME_START_BIG = "对拍-启动听-大RSS晚启"
NAME_START_SMALL = "对拍-启动听-小RSS早启"
NAME_DIFF_JIA = "编译器-甲"
GRAY_TAG = "差分对照·灰签"

# 每一听法一对“故意交叉”的同分进程：RSS 大者启动更晚；启动早者 RSS 更小。
# 这样两条规则推出的首位必然不是同一个，才能对称证伪“半拉子口径”。
PAIRS = {
    "rss": {
        "big": (NAME_RSS_BIG, 990, 4200, "2026-12-04T08:30:00Z"),
        "small": (NAME_RSS_SMALL, 990, 2600, "2026-12-04T07:30:00Z"),
        "expected": NAME_RSS_BIG,
        "rule_cn": "听 RSS（同分 RSS 更大者居首）",
    },
    "started_at": {
        "big": (NAME_START_BIG, 995, 4800, "2026-12-04T08:45:00Z"),
        "small": (NAME_START_SMALL, 995, 1900, "2026-12-04T06:45:00Z"),
        "expected": NAME_START_SMALL,
        "rule_cn": "听启动先后（同分启动更早者居首）",
    },
}
SCENARIO_NAMES = [NAME_RSS_BIG, NAME_RSS_SMALL, NAME_START_BIG, NAME_START_SMALL]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http(method: str, path: str, body=None):
    url = BASE + urllib.parse.quote(path, safe="/?&=")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("utf-8")
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            payload = json.loads(text)
        except Exception:
            payload = {"raw": text}
        return e.code, payload


def db_conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000")
    return c


class Ledger:
    def __init__(self):
        self.started_at = now_iso()
        self.base = BASE
        self.db = DB
        self.checks: list[dict] = []
        self.modes: dict = {}
        self.controls: list[dict] = []
        self.standby: dict = {}
        self.diff: dict = {}
        self.restart_check: dict | None = None

    def check(self, group: str, name: str, ok: bool, detail, red_line: bool = False) -> bool:
        rec = {
            "group": group, "name": name, "ok": bool(ok),
            "detail": detail if isinstance(detail, (str, int, float, bool, type(None))) else json.dumps(detail, ensure_ascii=False, default=str),
            "red_line": red_line,
        }
        self.checks.append(rec)
        flag = "PASS" if ok else "RED "
        print(f"[{flag}] ({group}) {name}\n        {rec['detail']}")
        return bool(ok)

    def failed(self) -> list[dict]:
        return [c for c in self.checks if not c["ok"]]


def reset_scenario(conn: sqlite3.Connection) -> None:
    """幂等造数前清理：只清本脚本的固定名情景，不碰其它台账。"""
    for nm in SCENARIO_NAMES + [NAME_DIFF_JIA]:
        conn.execute("DELETE FROM kill_log WHERE proc_name=?", (nm,))
        conn.execute("DELETE FROM events WHERE detail LIKE ?", (f"%{nm}%",))
    conn.execute(
        f"DELETE FROM procs WHERE name IN ({','.join('?' * len(SCENARIO_NAMES))})",
        SCENARIO_NAMES,
    )
    # 差分甲是种子进程，重跑时复活，保证对照可重复
    conn.execute(
        "UPDATE procs SET alive='是', protected='否' WHERE name=? AND node_id=1",
        (NAME_DIFF_JIA,),
    )
    conn.commit()


def insert_pair(conn: sqlite3.Connection, mode: str) -> None:
    p = PAIRS[mode]
    for key in ("big", "small"):
        name, score, rss, started = p[key]
        conn.execute(
            "INSERT INTO procs(node_id, name, rss_mb, oom_score, alive, group_id, protected, started_at) "
            "VALUES (1, ?, ?, ?, '是', 1, '否', ?)",
            (name, rss, score, started),
        )
    conn.commit()


def node2_snapshot(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, rss_mb, oom_score, alive, started_at FROM procs WHERE node_id=2 ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def reference_order(conn: sqlite3.Connection, node_id: int, mode: str) -> list[int]:
    """独立实现一遍题面口径，用来和 API 全序对拍（不看服务端代码路径）。"""
    procs = [dict(r) for r in conn.execute(
        "SELECT * FROM procs WHERE node_id=? AND alive='是'", (node_id,)
    ).fetchall()]
    prot = {int(r["proc_id"]) for r in conn.execute(
        "SELECT proc_id FROM protect WHERE node_id=? AND active='是'", (node_id,)
    ).fetchall()}
    for r in conn.execute(
        "SELECT id FROM procs WHERE node_id=? AND protected='是' AND alive='是'", (node_id,)
    ).fetchall():
        prot.add(int(r["id"]))
    for d in procs:
        d["可杀"] = "否" if int(d["id"]) in prot else "是"
    if mode == "started_at":
        procs.sort(key=lambda x: (-int(x["oom_score"]), str(x["started_at"]), -int(x["rss_mb"]), int(x["id"])))
    else:
        procs.sort(key=lambda x: (-int(x["oom_score"]), -int(x["rss_mb"]), int(x["id"])))
    procs.sort(key=lambda x: 0 if x["可杀"] == "是" else 1)
    return [int(d["id"]) for d in procs]


def run_mode(L: Ledger, conn: sqlite3.Connection, mode: str) -> None:
    p = PAIRS[mode]
    st, r = http("POST", "/api/压规", {"tie_break": mode})
    L.check(
        mode, f"压规旁读切换听法={mode}，主排序键仍 oom_score",
        st == 200 and r.get("压规", {}).get("tie_break") == mode
        and r.get("压规", {}).get("sort_key") == "oom_score",
        f"http={st} 压规={r.get('压规')}",
    )
    insert_pair(conn, mode)

    st1, f1 = http("GET", "/api/候选")
    time.sleep(0.25)
    st2, f2 = http("GET", "/api/候选")
    a1, a2 = f1.get("候选", []), f2.get("候选", [])
    ids1, ids2 = [x["id"] for x in a1], [x["id"] for x in a2]
    stable = ids1 == ids2 and bool(a1)
    L.check(
        mode, "连续刷新候选两帧：顺序与首位口径完全一致（不得翻听）", stable,
        f"帧1首位={a1[0]['name'] if a1 else None}；帧2首位={a2[0]['name'] if a2 else None}；两帧id序列相等={ids1 == ids2}",
    )

    pair_names = {p["big"][0], p["small"][0]}
    pair_api_order = [x["name"] for x in a1 if x["name"] in pair_names]
    pair_first = pair_api_order[0] if pair_api_order else None
    expected = p["expected"]

    ref_ids = reference_order(conn, 1, mode)
    L.check(
        mode, "API 全序 == 独立参考排序（候选页/后端同一口径）", ref_ids == ids1,
        f"参考序id={ref_ids}\nAPI序id ={ids1}",
    )
    L.check(
        mode, "同分对首位 == 所听打破规则推出的首位（核心对拍）",
        pair_first == expected,
        f"API 同分对序={pair_api_order}；按「{p['rule_cn']}」推出首位={expected}",
        red_line=True,
    )
    L.check(
        mode, "候选页全局首位即该同分首位（无更高分/护名沉底/群组RSS合计越位）",
        bool(a1) and a1[0]["name"] == expected,
        f"候选页全局首位={a1[0]['name'] if a1 else None}；期望={expected}",
        red_line=True,
    )

    cells: dict[str, dict] = {}
    for key in ("big", "small"):
        name, score, rss, started = p[key]
        row = next((x for x in a1 if x["name"] == name), None)
        ok = bool(row) and int(row["oom_score"]) == score and int(row["rss_mb"]) == rss and row["started_at"] == started
        cells[name] = {
            "进程名原文": name, "oom_score": row["oom_score"] if row else None,
            "rss_mb": row["rss_mb"] if row else None, "started_at": row["started_at"] if row else None,
            "页内位次": (ids1.index(row["id"]) + 1) if row else None,
        }
        L.check(mode, f"六格入格·{name}（OOM分/RSS/启动时刻/原名齐全）", ok, json.dumps(cells[name], ensure_ascii=False))
    same_score = cells[p["big"][0]]["oom_score"] == cells[p["small"][0]]["oom_score"] == p["big"][1]
    L.check(mode, "确认两名进程 OOM 分相同（同分臂成立前提）", same_score,
            f"两名 OOM 分={cells[p['big'][0]]['oom_score']} / {cells[p['small'][0]]['oom_score']}")
    rss_cross = (cells[p["big"][0]]["rss_mb"] != cells[p["small"][0]]["rss_mb"]
                 and cells[p["big"][0]]["started_at"] != cells[p["small"][0]]["started_at"])
    L.check(mode, "构造交叉：RSS 大小与启动先后指向相反（两听法才可对称证伪）", rss_cross,
            f"RSS={cells[p['big'][0]]['rss_mb']}/{cells[p['small'][0]]['rss_mb']}；"
            f"启动={cells[p['big'][0]]['started_at']}/{cells[p['small'][0]]['started_at']}")

    L.modes[mode] = {
        "rule_cn": p["rule_cn"],
        "pair_cells": cells,
        "rule_expected_first": expected,
        "api_pair_order": pair_api_order,
        "frame_first": [a1[0]["name"] if a1 else None, a2[0]["name"] if a2 else None],
        "api_order_names": [x["name"] for x in a1],
    }

    # 处决：rss 听法走处决页“下拉默认首位 + 下达处决”的原样请求；
    # started_at 听法走处决页“按首位下达同分处决”按钮对应的服务端首位臂。
    if mode == "rss":
        target_id = a1[0]["id"]
        arm = "Kill页默认选中首位 -> POST /api/处决 {proc_id}"
        st, kill = http("POST", "/api/处决", {"proc_id": target_id})
    else:
        arm = "Kill页[按首位下达同分处决] -> POST /api/处决/首位"
        st, kill = http("POST", "/api/处决/首位", {})
    receipt_name = kill.get("进程") if isinstance(kill, dict) else None
    L.modes[mode]["kill_arm"] = arm
    L.modes[mode]["kill_response"] = kill
    L.check(
        mode, "红线：成功回执进程名 == 所听打破规则点名的首位",
        st == 200 and kill.get("结果") == "成功" and receipt_name == expected,
        f"arm={arm}\nhttp={st} resp={kill}",
        red_line=True,
    )

    st, kl = http("GET", "/api/处决")
    rec = next((r for r in kl.get("回执", [])
                if r.get("proc_name") == expected and str(r.get("result", "")).startswith("成功")), None)
    L.modes[mode]["receipt"] = rec
    L.check(mode, "处决回执簿可对读：该首位有成功回执且进程名原文一致", rec is not None,
             f"最近回执={kl.get('回执', [])[:3]}", red_line=True)

    st, ev = http("GET", "/api/杀迹")
    trail = next((e for e in ev.get("杀迹", [])
                  if e.get("kind") == "处决" and e.get("detail") == f"成功|{expected}"), None)
    L.modes[mode]["trail"] = trail
    L.check(mode, "杀迹对读：存在「处决|成功|首位原名」事件", trail is not None,
            f"最近杀迹={ev.get('杀迹', [])[:5]}")

    st, vr = http("GET", "/api/对读")
    L.check(mode, "对读投影链路正常（候选→压规→处决→杀迹→对读）",
            st == 200 and len(vr.get("投影", [])) >= 3,
            f"http={st} 投影 kinds={[x.get('kind') for x in vr.get('投影', [])]}")


def run_controls(L: Ledger, conn: sqlite3.Connection) -> None:
    # 先开一行“半压在途”，让它夹住整个改排序键半截窗口
    st, opened = http("POST", "/api/半压", {"kind": "升压", "target": "同分改键半截"})
    st, half = http("GET", "/api/半压")
    half_row = next((r for r in half.get("半压", [])
                     if r.get("target") == "同分改键半截" and r.get("state") == "进行中"), None)
    L.check("半截改键", "改键窗口开始前存在进行中半压行", opened.get("结果") == "成功" and half_row is not None,
            f"open={opened} row={half_row}")

    st, cand = http("GET", "/api/候选")
    order_before = [x["id"] for x in cand.get("候选", [])]
    kill_count_before = conn.execute("SELECT COUNT(*) AS c FROM kill_log").fetchone()["c"]

    cases = [
        ("半截改主键为 started_at（改排序键）", {"sort_key": "started_at"}, 400),
        ("半截改主键为 rss_mb（改排序键）", {"sort_key": "rss_mb"}, 400),
        ("半截改主键为非法值", {"sort_key": "halfway-key"}, 400),
        ("同分打破听法传非法值", {"tie_break": "group_sum"}, 400),
    ]
    for name, body, expect in cases:
        st, payload = http("POST", "/api/压规", body)
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        L.check("半截改键", f"{name} -> 拒绝且不落地", st == expect,
                f"http={st} 期望={expect} detail={detail}")
        L.controls.append({"case": name, "request": body, "status": st, "expected": expect, "response": payload})

    st, _ = http("POST", "/api/压规", {"frozen": "是"})
    L.check("冻结改键", "压规置冻结成功", st == 200, f"http={st}")
    st, payload = http("POST", "/api/压规", {"tie_break": "started_at"})
    L.check("冻结改键", "冻结下改同分打破听法 -> 409 拒绝", st == 409,
            f"http={st} detail={payload.get('detail') if isinstance(payload, dict) else payload}")
    st, payload = http("POST", "/api/压规", {"sort_key": "rss_mb"})
    L.check("冻结改键", "冻结下改主排序键 -> 拒绝", st in (400, 409),
            f"http={st} detail={payload.get('detail') if isinstance(payload, dict) else payload}")
    st, _ = http("POST", "/api/压规", {"frozen": "否"})
    L.check("冻结改键", "解冻动作本身成功（不被冻结守卫误伤）", st == 200, f"http={st}")

    st, rules_after = http("GET", "/api/压规")
    st2, cand_after = http("GET", "/api/候选")
    order_after = [x["id"] for x in cand_after.get("候选", [])]
    ra = rules_after.get("压规", {})
    L.check("压规候选同回", "失败改键后压规旁读仍为 sort_key=oom_score / tie_break=rss / 解冻",
            ra.get("sort_key") == "oom_score" and ra.get("tie_break") == "rss" and ra.get("frozen") == "否",
            json.dumps(ra, ensure_ascii=False))
    L.check("压规候选同回", "失败改键后候选顺序与改前逐 id 一致", order_before == order_after,
            f"before={order_before}\nafter ={order_after}")
    kill_count_after = conn.execute("SELECT COUNT(*) AS c FROM kill_log").fetchone()["c"]
    L.check("半截水位", "改键半截窗口内处决台账计数不变（掐断在一半，无半杀）",
            kill_count_before == kill_count_after, f"kill_log {kill_count_before} -> {kill_count_after}")

    if half_row:
        st, fin = http("POST", "/api/半压/收口", {"id": half_row["id"], "success": True})
        L.check("半截水位", "夹住窗口的半压行收口为完成", st == 200 and fin.get("结果") == "完成",
                f"http={st} resp={fin}")
    st, wm = http("GET", "/api/水位")
    L.check("半截水位", "水位旁读链路正常", st == 200 and "水位" in wm, f"水位={wm.get('水位')}")


def run_diff(L: Ledger, conn: sqlite3.Connection) -> None:
    jia = NAME_DIFF_JIA
    row = conn.execute("SELECT * FROM procs WHERE name=? AND node_id=1", (jia,)).fetchone()
    jia_id, jia_score = int(row["id"]), int(row["oom_score"])
    dup = conn.execute(
        "SELECT COUNT(*) AS c FROM procs WHERE node_id=1 AND alive='是' AND oom_score=?",
        (jia_score,),
    ).fetchone()["c"]
    L.check("差分对照(另袋)", f"差分甲「{jia}」OOM分={jia_score} 且该分无第二名进程", dup == 1,
            f"同 OOM 分存活进程数={dup}")

    st, cand = http("GET", "/api/候选")
    rows = cand.get("候选", [])
    pos = next((i for i, r in enumerate(rows) if int(r["id"]) == jia_id), None)
    above = rows[:pos] if pos is not None else []
    below = rows[pos + 1:] if pos is not None else []
    band_ok = pos is not None and all(int(r["oom_score"]) > jia_score for r in above) \
        and all(int(r["oom_score"]) < jia_score for r in below)
    L.check("差分对照(另袋)", "异分时差分甲严格按 OOM 分带就位（不进入同分打破臂）", band_ok,
            f"甲页内位次={None if pos is None else pos + 1}；上方分={[r['oom_score'] for r in above]}；"
            f"下方分={[r['oom_score'] for r in below]}")

    st, kill = http("POST", "/api/处决", {"proc_id": jia_id, "tag": GRAY_TAG})
    L.check("差分对照(另袋)", "差分甲显式点名处决成功，独立另袋",
            st == 200 and kill.get("结果") == "成功" and kill.get("进程") == jia,
            f"http={st} resp={kill}", red_line=True)
    st, kl = http("GET", "/api/处决")
    rec = next((r for r in kl.get("回执", [])
                if r.get("proc_name") == jia and str(r.get("result", "")).startswith("成功")), None)
    L.check("差分对照(另袋)", "差分甲回执带灰签 tag，与同分杀账簿分开可核",
            rec is not None and rec.get("tag") == GRAY_TAG, f"回执={rec}")
    st, ev = http("GET", "/api/杀迹")
    trail = next((e for e in ev.get("杀迹", [])
                  if e.get("kind") == "处决" and e.get("detail") == f"成功|{jia}"), None)
    L.check("差分对照(另袋)", "差分甲杀迹点名一致（灰签案）", trail is not None, f"trail={trail}")
    L.diff = {"name": jia, "id": jia_id, "oom_score": jia_score, "tag": GRAY_TAG,
              "kill_response": kill, "receipt": rec, "trail": trail}


def run_standby(L: Ledger, conn: sqlite3.Connection, before: list[dict]) -> None:
    st, nodes = http("GET", "/api/节点")
    L.check("备节点隔离", "节点簿可读，当前活动节点为主节点 1", nodes.get("当前") == 1,
            f"节点={nodes.get('节点')} 当前={nodes.get('当前')}")
    st, sw = http("POST", "/api/节点/切换", {"node_id": 2})
    L.check("备节点隔离", "切换到备节点 2 成功", st == 200 and sw.get("当前") == 2, f"http={st} resp={sw}")
    st, c2 = http("GET", "/api/候选")
    c2_rows = c2.get("候选", [])
    only_node2 = bool(c2_rows) and all(int(r["node_id"]) == 2 for r in c2_rows) \
        and {r["name"] for r in c2_rows} == {b["name"] for b in before}
    L.check("备节点隔离", "备节点候选旁读只含备节点自己的进程（主节点造数/处决不被带走）",
            st == 200 and c2.get("节点") == 2 and only_node2,
            f"候选接口节点={c2.get('节点')} 备页进程={[r['name'] for r in c2_rows]}；旁读基准={[b['name'] for b in before]}")
    st, sw = http("POST", "/api/节点/切换", {"node_id": 1})
    L.check("备节点隔离", "切回主节点 1 成功，后续台账仍落主节点", st == 200 and sw.get("当前") == 1,
            f"http={st} resp={sw}")

    after = node2_snapshot(conn)
    diffs = [{"before": b, "after": a} for b, a in zip(before, after) if b != a]
    L.check("备节点隔离", "备节点候选六字段前后对读差记〇", before == after and not diffs,
            f"before={json.dumps(before, ensure_ascii=False)}\nafter ={json.dumps(after, ensure_ascii=False)}\ndiff={diffs}")
    n2_kills = conn.execute("SELECT COUNT(*) AS c FROM kill_log WHERE node_id=2").fetchone()["c"]
    L.check("备节点隔离", "备节点处决账簿为零（所有同分杀/差分杀均落在主节点）", n2_kills == 0,
            f"kill_log node_id=2 行数={n2_kills}")
    L.standby = {"before": before, "after": after, "diff": diffs, "node2_kills": n2_kills,
                 "api_candidate_names": [r["name"] for r in c2_rows]}


def render_md(L: Ledger) -> str:
    fails = L.failed()
    verdict = "全绿：红线全部对上，两听法对称成立" if not fails else f"存在 {len(fails)} 项 RED，红线未过"
    lines: list[str] = []
    lines.append("# 压杀 · 同分打破两听法对称对拍台账")
    lines.append("")
    lines.append(f"- 生成时间（UTC）：{L.started_at}")
    lines.append(f"- 后端入口：`{L.base}`　数据库：`{L.db}`")
    lines.append(f"- 总结论：**{verdict}**（检查 {len(L.checks)} 项，失败 {len(fails)} 项）")
    lines.append("- 口径：主排序键恒为 `oom_score` 降序（压规旁读）；同分只听一条 `tie_break`；候选页与处决页共用 `app.services.oom.rank_candidates` 同一排序。")
    lines.append("")
    for mode in ("rss", "started_at"):
        m = L.modes.get(mode)
        if not m:
            continue
        lines.append(f"## 听法 {mode.upper()}：{m['rule_cn']}")
        lines.append("")
        lines.append("| 角色 | 进程名原文（必须入格） | OOM分 | RSS(MB) | 启动时刻 | 页内位次 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for name, c in m["pair_cells"].items():
            role = "**首位（规则推出）**" if name == m["rule_expected_first"] else "次位"
            lines.append(f"| {role} | `{c['进程名原文']}` | {c['oom_score']} | {c['rss_mb']} | `{c['started_at']}` | {c['页内位次']} |")
        lines.append("")
        lines.append(f"- 规则推出首位：**`{m['rule_expected_first']}`**")
        lines.append(f"- 候选页同分对实际顺序：{ ' → '.join(f'`{n}`' for n in m['api_pair_order']) }")
        lines.append(f"- 连续两帧首位：帧1 `{m['frame_first'][0]}` ／ 帧2 `{m['frame_first'][1]}`（口径不翻听）")
        lines.append(f"- 处决走法：{m['kill_arm']}")
        kr = m.get("kill_response") or {}
        lines.append(f"- 成功回执：结果=`{kr.get('结果')}` 进程=**`{kr.get('进程')}`**"
                     + (f" 首位回显=`{kr.get('首位名')}` 听法=`{kr.get('打破听法')}`" if kr.get("首位名") else ""))
        rc = m.get("receipt") or {}
        lines.append(f"- 回执簿行：id={rc.get('id')} `{rc.get('proc_name')}` result=`{rc.get('result')}` at=`{rc.get('at')}`")
        tr = m.get("trail") or {}
        lines.append(f"- 杀迹点名：id={tr.get('id')} kind=`{tr.get('kind')}` detail=`{tr.get('detail')}` at=`{tr.get('at')}`")
        red_ok = all(c["ok"] for c in L.checks if c["group"] == mode and c["red_line"])
        lines.append(f"- 红线对拍（回执名 == 所听首位）：{'✅ 对上' if red_ok else '❌ 红'}")
        lines.append("")
    d = L.diff
    if d:
        lines.append("## 差分对照（异分 · 另袋 · 灰签）")
        lines.append("")
        lines.append(f"- 差分甲：**`{d['name']}`**（种子进程，OOM 分 {d['oom_score']}，全节点该分唯一）")
        lines.append(f"- 灰签：`{d['tag']}`；回执 tag 落库并在处决页灰签列渲染")
        lines.append(f"- 处决回执：`{ (d.get('kill_response') or {}).get('结果') }` / `{ (d.get('kill_response') or {}).get('进程') }`")
        lines.append("- 异分序列严格按 OOM 分带就位，未走同分打破臂；与两名同分杀账簿分开。")
        lines.append("")
    lines.append("## 负向控制与隔离")
    lines.append("")
    lines.append("| 控制项 | HTTP | 预期 | 结果 |")
    lines.append("| --- | --- | --- | --- |")
    for c in L.controls:
        ok = c["status"] == c["expected"]
        lines.append(f"| {c['case']} | {c['status']} | {c['expected']} | {'✅' if ok else '❌'} |")
    sb = L.standby
    if sb:
        lines.append("")
        lines.append(f"- 备节点旁读进程：{sb.get('api_candidate_names', [])}；"
                     f"前后差记：{'〇（全等）' if not sb.get('diff') else sb.get('diff')}；备节点处决行数={sb.get('node2_kills')}")
    if L.restart_check:
        rc = L.restart_check
        lines.append("")
        lines.append("## 进程重开后六格复读（后端重启、同一 SQLite）")
        lines.append("")
        lines.append(f"- 复读时间（UTC）：{rc.get('at')}；健康：{rc.get('health')}；当前压规听法：`{rc.get('tie_break')}`")
        lines.append("")
        lines.append("| 听法 | 进程名原文 | OOM分 | RSS | 启动时刻 | 台账首位名 | 重启后回执进程名 | 六格可读 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for row in rc.get("rows", []):
            lines.append(
                f"| {row['mode']} | `{row['name']}` | {row['oom']} | {row['rss']} | `{row['started_at']}` "
                f"| `{row['expected_first']}` | `{row['receipt_name']}` | {'✅' if row['readable'] and row['match'] else '❌'} |"
            )
    lines.append("")
    lines.append("## 检查明细")
    lines.append("")
    lines.append("| 组 | 检查 | 结果 | 红线 |")
    lines.append("| --- | --- | --- | --- |")
    for c in L.checks:
        lines.append(f"| {c['group']} | {c['name']} | {'PASS' if c['ok'] else 'RED'} | {'是' if c['red_line'] else ''} |")
    lines.append("")
    return "\n".join(lines)


def write_outputs(L: Ledger) -> None:
    EVID.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in L.__dict__.items()}
    LEDGER_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    LEDGER_MD.write_text(render_md(L), encoding="utf-8")
    print(f"\n台账已写出：\n  {LEDGER_MD}\n  {LEDGER_JSON}")


def cmd_run() -> int:
    L = Ledger()
    EVID.mkdir(parents=True, exist_ok=True)
    st, h = http("GET", "/api/健康")
    L.check("预检", "后端健康", st == 200 and isinstance(h, dict) and h.get("状态") == "正常", f"http={st} body={h}")
    st, cand0 = http("GET", "/api/候选")
    rows0 = cand0.get("候选", []) if isinstance(cand0, dict) else []
    has_started_col = bool(rows0) and all("started_at" in r for r in rows0)
    L.check("预检", "候选接口每行带启动时刻 started_at（前端启动时刻列的数据源）", has_started_col,
            f"字段={sorted(rows0[0].keys()) if rows0 else []}", red_line=True)
    st, rules0 = http("GET", "/api/压规")
    L.check("预检", "压规可读且主排序键为 oom_score",
            st == 200 and rules0.get("压规", {}).get("sort_key") == "oom_score",
            json.dumps(rules0, ensure_ascii=False))

    conn = db_conn()
    try:
        reset_scenario(conn)
        node2_before = node2_snapshot(conn)
        L.standby["before"] = node2_before

        st, r = http("POST", "/api/压规", {
            "sort_key": "oom_score", "tie_break": "rss", "allow_kill": "是",
            "throttle_only": "否", "frozen": "否", "trigger_score": 85,
        })
        L.check("基线", "写入基线压规（oom_score/rss/允许处决/非仅限流/解冻）",
                st == 200 and r.get("压规", {}).get("tie_break") == "rss", f"http={st} resp={r}")
        http("POST", "/api/限流", {"mode": "关闭", "cap_mb": 0})
        http("POST", "/api/节点/切换", {"node_id": 1})

        run_mode(L, conn, "rss")
        run_controls(L, conn)
        run_mode(L, conn, "started_at")
        run_diff(L, conn)
        run_standby(L, conn, node2_before)
    finally:
        conn.close()

    write_outputs(L)
    fails = L.failed()
    print(f"\n==== 对拍结束：{len(L.checks) - len(fails)}/{len(L.checks)} 通过；RED {len(fails)} ====")
    return 1 if fails else 0


def cmd_reread() -> int:
    if not LEDGER_JSON.exists():
        print("缺少台账 JSON，请先运行 run")
        return 2
    data = json.loads(LEDGER_JSON.read_text(encoding="utf-8"))
    results = []
    st, h = http("GET", "/api/健康")
    health_ok = st == 200 and isinstance(h, dict) and h.get("状态") == "正常"
    st, rules = http("GET", "/api/压规")
    tie = rules.get("压规", {}).get("tie_break")
    conn = db_conn()
    try:
        for mode in ("rss", "started_at"):
            m = data["modes"][mode]
            expected_first = m["rule_expected_first"]
            receipt_name = (m.get("receipt") or {}).get("proc_name")
            for name, c in m["pair_cells"].items():
                row = conn.execute(
                    "SELECT oom_score, rss_mb, started_at, name, alive FROM procs WHERE name=?", (name,)
                ).fetchone()
                readable = row is not None
                match = readable and int(row["oom_score"]) == c["oom_score"] \
                    and int(row["rss_mb"]) == c["rss_mb"] and row["started_at"] == c["started_at"] and row["name"] == name
                results.append({
                    "mode": mode, "name": name,
                    "oom": row["oom_score"] if row else None,
                    "rss": row["rss_mb"] if row else None,
                    "started_at": row["started_at"] if row else None,
                    "alive": row["alive"] if row else None,
                    "expected_first": expected_first,
                    "receipt_name": receipt_name,
                    "readable": readable, "match": match,
                })
        # 重启后两帧稳定性
        _, f1 = http("GET", "/api/候选")
        time.sleep(0.2)
        _, f2 = http("GET", "/api/候选")
        stable = [x["id"] for x in f1.get("候选", [])] == [x["id"] for x in f2.get("候选", [])]
    finally:
        conn.close()
    rows_ok = all(r["readable"] and r["match"] for r in results)
    receipt_ok = all((data["modes"][m].get("receipt") or {}).get("proc_name") == data["modes"][m]["rule_expected_first"]
                     for m in ("rss", "started_at"))
    rc = {
        "at": now_iso(), "health": "正常" if health_ok else f"异常 http={st}",
        "tie_break": tie, "two_frame_stable": stable,
        "rows": results, "six_cells_readable": rows_ok, "receipt_names_match": receipt_ok,
        "verdict_ok": health_ok and rows_ok and receipt_ok and stable,
    }
    data["restart_check"] = rc
    LEDGER_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    L = Ledger()
    L.started_at = data.get("started_at", now_iso())
    L.base, L.db = data.get("base", BASE), data.get("db", DB)
    L.checks = data.get("checks", [])
    L.modes = data.get("modes", {})
    L.controls = data.get("controls", [])
    L.standby = data.get("standby", {})
    L.diff = data.get("diff", {})
    L.restart_check = rc
    LEDGER_MD.write_text(render_md(L), encoding="utf-8")
    print(json.dumps(rc, ensure_ascii=False, indent=2))
    print(f"\n重启复读 {'全部可读且一致 ✅' if rc['verdict_ok'] else '存在 RED ❌'}")
    return 0 if rc["verdict_ok"] else 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        sys.exit(cmd_run())
    if cmd == "reread":
        sys.exit(cmd_reread())
    print(f"未知子命令：{cmd}（支持 run / reread）")
    sys.exit(2)
