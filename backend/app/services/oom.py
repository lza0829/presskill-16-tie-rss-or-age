from __future__ import annotations
import sqlite3
from app.services.common import now, row_dict


PRIMARY_SORT_KEY = "oom_score"
TIE_BREAK_RSS = "rss"              # 听 RSS：oom 分相同时 RSS 更大者居首
TIE_BREAK_STARTED = "started_at"   # 听启动先后：oom 分相同时启动时刻更早者居首
TIE_BREAKS = (TIE_BREAK_RSS, TIE_BREAK_STARTED)


def active_node_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM nodes WHERE active='是' ORDER BY id LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("无活动节点")
    return int(row["id"])


def get_pressure(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute("SELECT * FROM pressure WHERE node_id=?", (node_id,)).fetchone()
    return row_dict(row)


def get_rules(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM rules WHERE id=1").fetchone()
    return row_dict(row)


def get_watermarks(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute("SELECT * FROM watermarks WHERE node_id=?", (node_id,)).fetchone()
    return row_dict(row)


def get_throttle(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute("SELECT * FROM throttle WHERE node_id=?", (node_id,)).fetchone()
    return row_dict(row)


def add_event(conn: sqlite3.Connection, node_id: int, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO events(node_id, kind, detail, at) VALUES (?,?,?,?)",
        (node_id, kind, detail, now()),
    )


def protected_ids(conn: sqlite3.Connection, node_id: int) -> set[int]:
    rows = conn.execute(
        "SELECT proc_id FROM protect WHERE node_id=? AND active='是'",
        (node_id,),
    ).fetchall()
    ids = {int(r["proc_id"]) for r in rows}
    for r in conn.execute(
        "SELECT id FROM procs WHERE node_id=? AND protected='是' AND alive='是'",
        (node_id,),
    ):
        ids.add(int(r["id"]))
    return ids


def tie_break_mode(rules: dict | None) -> str:
    """当前唯一生效的同分打破听法；一次只听一种，非法值回退 RSS。"""
    mode = (rules or {}).get("tie_break") or TIE_BREAK_RSS
    return mode if mode in TIE_BREAKS else TIE_BREAK_RSS


def rank_candidates(items: list[dict], rules: dict) -> list[dict]:
    """候选队列的唯一排序口径，候选页与处决页共用，禁止各排各的。

    主键恒为 oom_score 降序（压规排序键旁读始终是 oom_score）；
    仅当 oom 分相同时才进入同分打破臂，且只听当前选中的一条规则：
      rss        -> RSS 更大者居首（再以 id 兜底，保证点名唯一可核）
      started_at -> 启动时刻更早者居首（RSS 再大不得越位；再以 RSS、id 兜底）
    受护沉底是保护档，在同口径排名之后做稳定沉底，不参与、也不改变同分打破。
    """
    mode = tie_break_mode(rules)
    if mode == TIE_BREAK_STARTED:
        items.sort(key=lambda x: (
            -int(x["oom_score"]),
            str(x.get("started_at") or ""),
            -int(x["rss_mb"]),
            int(x["id"]),
        ))
    else:
        items.sort(key=lambda x: (
            -int(x["oom_score"]),
            -int(x["rss_mb"]),
            int(x["id"]),
        ))
    # 稳定排序：可杀在前、受护沉底；组内顺序保持上面的打破口径。
    items.sort(key=lambda x: 0 if x.get("可杀") == "是" else 1)
    return items


def list_candidates(conn: sqlite3.Connection, node_id: int) -> list[dict]:
    rules = get_rules(conn)
    rows = conn.execute(
        "SELECT * FROM procs WHERE node_id=? AND alive='是' ORDER BY id",
        (node_id,),
    ).fetchall()
    prot = protected_ids(conn, node_id)
    items = []
    for r in rows:
        d = row_dict(r)
        d["受护"] = "是" if int(d["id"]) in prot else "否"
        d["可杀"] = "否" if d["受护"] == "是" else "是"
        items.append(d)
    return rank_candidates(items, rules)


def first_killable(items: list[dict]) -> dict | None:
    """处决页首位点名对象：排序后第一个可杀进程（与候选页首位同一条口径）。"""
    for x in items:
        if x.get("可杀") == "是":
            return x
    return None


def execute_kill(conn: sqlite3.Connection, node_id: int, proc_id: int, tag: str = "") -> dict:
    """处决统一核心：候选页排序口径 -> 点名 -> 回执/杀迹/对读同事务落账。"""
    rules = get_rules(conn)
    th = get_throttle(conn, node_id)
    p = get_pressure(conn, node_id)
    score = float(p.get("score") or 0)
    proc = conn.execute(
        "SELECT * FROM procs WHERE id=? AND node_id=?", (proc_id, node_id)
    ).fetchone()
    if not proc:
        raise LookupError("进程不存在")
    name = proc["name"]
    result = "成功"
    if rules.get("frozen") == "是":
        result = "失败:压规已冻结"
    elif rules.get("allow_kill") != "是" or rules.get("throttle_only") == "是":
        result = "失败:仅限流禁处决"
    elif th.get("mode") == "开启" and rules.get("throttle_only") == "是":
        result = "失败:限流档禁处决"
    elif proc["alive"] != "是":
        result = "失败:已死"
    elif int(proc["id"]) in protected_ids(conn, node_id):
        result = "失败:受护"
    else:
        conn.execute(
            "UPDATE procs SET alive='否' WHERE id=?", (proc_id,)
        )
        # 处决释放该进程 RSS，压力册同步回落
        bump_pressure(conn, node_id, -int(proc["rss_mb"]))
        score = float(get_pressure(conn, node_id).get("score") or 0)
    conn.execute(
        "INSERT INTO kill_log(node_id, proc_id, proc_name, result, score_seen, tag, at) "
        "VALUES (?,?,?,?,?,?,?)",
        (node_id, proc_id, name, result, score, tag or None, now()),
    )
    add_event(conn, node_id, "处决", f"{result}|{name}")
    refresh_verify(conn, node_id)
    return {"结果": result, "进程": name, "proc_id": int(proc_id), "压感分": score, "tag": tag or None}


def refresh_verify(conn: sqlite3.Connection, node_id: int) -> None:
    p = get_pressure(conn, node_id)
    alive = conn.execute(
        "SELECT COUNT(*) AS c, COALESCE(SUM(rss_mb),0) AS s FROM procs WHERE node_id=? AND alive='是'",
        (node_id,),
    ).fetchone()
    dead = conn.execute(
        "SELECT COUNT(*) AS c FROM procs WHERE node_id=? AND alive='否'",
        (node_id,),
    ).fetchone()
    th = get_throttle(conn, node_id)
    projections = [
        ("压力册", f"占用{p.get('used_mb',0)}/{p.get('total_mb',0)} 分{p.get('score',0)}"),
        ("进程台账", f"存活{alive['c']} RSS合计{alive['s']} 已死{dead['c']}"),
        ("限流态", f"{th.get('mode','无')}|帽{th.get('cap_mb',0)}"),
    ]
    conn.execute("DELETE FROM verify_proj WHERE node_id=?", (node_id,))
    ts = now()
    for kind, proj in projections:
        conn.execute(
            "INSERT INTO verify_proj(node_id, kind, projection, at) VALUES (?,?,?,?)",
            (node_id, kind, proj, ts),
        )


def recompute_score(conn: sqlite3.Connection, node_id: int) -> float:
    p = get_pressure(conn, node_id)
    if not p or not p.get("total_mb"):
        return 0.0
    used = int(p["used_mb"])
    total = int(p["total_mb"])
    score = round(used / total * 100.0, 1)
    conn.execute(
        "UPDATE pressure SET score=?, at=? WHERE node_id=?",
        (score, now(), node_id),
    )
    return score


def bump_pressure(conn: sqlite3.Connection, node_id: int, delta_mb: int) -> dict:
    p = get_pressure(conn, node_id)
    used = max(0, min(int(p["total_mb"]), int(p["used_mb"]) + delta_mb))
    conn.execute(
        "UPDATE pressure SET used_mb=?, at=? WHERE node_id=?",
        (used, now(), node_id),
    )
    score = recompute_score(conn, node_id)
    out = get_pressure(conn, node_id)
    out["score"] = score
    return out
