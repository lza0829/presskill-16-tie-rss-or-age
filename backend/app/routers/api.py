from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now, row_dict
from app.services import oom as om

router = APIRouter()


class PressureBumpIn(BaseModel):
    delta_mb: int = 200


class KillIn(BaseModel):
    proc_id: int
    tag: str | None = None


class KillFirstIn(BaseModel):
    tag: str | None = None


class ThrottleIn(BaseModel):
    mode: str = "开启"
    cap_mb: int = 1024


class ProtectIn(BaseModel):
    proc_id: int
    reason: str = "临时护名"
    expires_at: str | None = None


class ProtectToggleIn(BaseModel):
    id: int
    active: str


class GroupMoveIn(BaseModel):
    proc_id: int
    group_id: int


class WatermarkIn(BaseModel):
    low_pct: float | None = None
    high_pct: float | None = None
    crit_pct: float | None = None


class RulesIn(BaseModel):
    trigger_score: float | None = None
    sort_key: str | None = None
    tie_break: str | None = None
    allow_kill: str | None = None
    throttle_only: str | None = None
    frozen: str | None = None


class NodeIn(BaseModel):
    node_id: int


class InflightIn(BaseModel):
    kind: str = "升压"
    target: str = Field(min_length=1, max_length=64)


class InflightFinishIn(BaseModel):
    id: int
    success: bool = True


class ReclaimIn(BaseModel):
    freed_mb: int = 512


@router.get("/压感")
def get_pressure():
    with db() as conn:
        nid = om.active_node_id(conn)
        p = om.get_pressure(conn, nid)
        wm = om.get_watermarks(conn, nid)
        return {"节点": nid, "压感": p, "水位": wm}


@router.post("/压感/加压")
def bump_up(body: PressureBumpIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        p = om.bump_pressure(conn, nid, abs(int(body.delta_mb)))
        om.add_event(conn, nid, "加压", f"+{body.delta_mb}")
        # open half-pressure if crossing trigger
        rules = om.get_rules(conn)
        if p.get("score", 0) >= float(rules.get("trigger_score", 85)):
            conn.execute(
                "INSERT INTO inflight(node_id, kind, target, state, score_at_start, at) VALUES (?,?,?,?,?,?)",
                (nid, "升压", "自动", "进行中", p.get("score", 0), now()),
            )
        om.refresh_verify(conn, nid)
        return {"节点": nid, "压感": p}


@router.post("/压感/降压")
def bump_down(body: PressureBumpIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        p = om.bump_pressure(conn, nid, -abs(int(body.delta_mb)))
        om.add_event(conn, nid, "降压", f"-{body.delta_mb}")
        om.refresh_verify(conn, nid)
        return {"节点": nid, "压感": p}


@router.get("/候选")
def candidates():
    with db() as conn:
        nid = om.active_node_id(conn)
        items = om.list_candidates(conn, nid)
        return {"节点": nid, "候选": items, "压规": om.get_rules(conn)}


@router.get("/处决")
def kill_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            "SELECT * FROM kill_log WHERE node_id=? ORDER BY id DESC LIMIT 40", (nid,)
        ).fetchall()
        return {"节点": nid, "回执": [row_dict(r) for r in rows]}


@router.post("/处决")
def do_kill(body: KillIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        try:
            return om.execute_kill(conn, nid, body.proc_id, (body.tag or "").strip())
        except LookupError:
            raise HTTPException(404, "进程不存在")


@router.post("/处决/首位")
def kill_first(body: KillFirstIn):
    """处决页“按首位下达”：服务端用候选同一条排序口径解析首位并直接点名处决。"""
    with db() as conn:
        nid = om.active_node_id(conn)
        top = om.first_killable(om.list_candidates(conn, nid))
        if not top:
            raise HTTPException(409, "当前没有可处决的首位候选")
        try:
            out = om.execute_kill(conn, nid, int(top["id"]), (body.tag or "").strip())
        except LookupError:
            raise HTTPException(404, "首位进程不存在")
        out["首位id"] = int(top["id"])
        out["首位名"] = top["name"]
        out["打破听法"] = om.tie_break_mode(om.get_rules(conn))
        return out


@router.get("/限流")
def throttle_get():
    with db() as conn:
        nid = om.active_node_id(conn)
        return {"节点": nid, "限流": om.get_throttle(conn, nid), "压规": om.get_rules(conn)}


@router.post("/限流")
def throttle_set(body: ThrottleIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        conn.execute(
            "UPDATE throttle SET mode=?, cap_mb=?, at=? WHERE node_id=?",
            (body.mode, body.cap_mb, now(), nid),
        )
        if body.mode == "开启":
            conn.execute(
                "UPDATE rules SET throttle_only='是' WHERE id=1"
            )
        om.add_event(conn, nid, "限流", f"{body.mode}|{body.cap_mb}")
        om.refresh_verify(conn, nid)
        return {"节点": nid, "限流": om.get_throttle(conn, nid)}


@router.get("/护名")
def protect_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            """
            SELECT pr.*, p.name AS proc_name FROM protect pr
            JOIN procs p ON p.id = pr.proc_id
            WHERE pr.node_id=? ORDER BY pr.id
            """,
            (nid,),
        ).fetchall()
        return {"节点": nid, "护名": [row_dict(r) for r in rows]}


@router.post("/护名")
def protect_add(body: ProtectIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        proc = conn.execute(
            "SELECT id FROM procs WHERE id=? AND node_id=?", (body.proc_id, nid)
        ).fetchone()
        if not proc:
            raise HTTPException(404, "进程不存在")
        conn.execute(
            "INSERT INTO protect(node_id, proc_id, reason, expires_at, active) VALUES (?,?,?,?, '是')",
            (nid, body.proc_id, body.reason, body.expires_at),
        )
        conn.execute("UPDATE procs SET protected='是' WHERE id=?", (body.proc_id,))
        om.add_event(conn, nid, "护名", f"+{body.proc_id}")
        om.refresh_verify(conn, nid)
        return {"结果": "成功"}


@router.post("/护名/切换")
def protect_toggle(body: ProtectToggleIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        row = conn.execute("SELECT * FROM protect WHERE id=? AND node_id=?", (body.id, nid)).fetchone()
        if not row:
            raise HTTPException(404, "护名不存在")
        conn.execute("UPDATE protect SET active=? WHERE id=?", (body.active, body.id))
        if body.active != "是":
            conn.execute("UPDATE procs SET protected='否' WHERE id=?", (row["proc_id"],))
        om.add_event(conn, nid, "护名切换", f"{body.id}->{body.active}")
        om.refresh_verify(conn, nid)
        return {"结果": "成功"}


@router.get("/群组")
def groups_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        groups = conn.execute(
            "SELECT * FROM groups WHERE node_id=? ORDER BY id", (nid,)
        ).fetchall()
        members = conn.execute(
            "SELECT id, name, rss_mb, group_id, alive FROM procs WHERE node_id=? ORDER BY id",
            (nid,),
        ).fetchall()
        return {
            "节点": nid,
            "群组": [row_dict(r) for r in groups],
            "成员": [row_dict(r) for r in members],
        }


@router.post("/群组/迁入")
def group_move(body: GroupMoveIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        g = conn.execute(
            "SELECT id FROM groups WHERE id=? AND node_id=?", (body.group_id, nid)
        ).fetchone()
        if not g:
            raise HTTPException(404, "群组不存在")
        conn.execute(
            "UPDATE procs SET group_id=? WHERE id=? AND node_id=?",
            (body.group_id, body.proc_id, nid),
        )
        om.add_event(conn, nid, "迁群", f"{body.proc_id}->{body.group_id}")
        om.refresh_verify(conn, nid)
        return {"结果": "成功"}


@router.get("/水位")
def watermarks_get():
    with db() as conn:
        nid = om.active_node_id(conn)
        return {"节点": nid, "水位": om.get_watermarks(conn, nid)}


@router.post("/水位")
def watermarks_set(body: WatermarkIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        cur = om.get_watermarks(conn, nid)
        low = body.low_pct if body.low_pct is not None else cur["low_pct"]
        high = body.high_pct if body.high_pct is not None else cur["high_pct"]
        crit = body.crit_pct if body.crit_pct is not None else cur["crit_pct"]
        conn.execute(
            "UPDATE watermarks SET low_pct=?, high_pct=?, crit_pct=? WHERE node_id=?",
            (low, high, crit, nid),
        )
        om.add_event(conn, nid, "改水位", f"{low}/{high}/{crit}")
        om.refresh_verify(conn, nid)
        return {"节点": nid, "水位": om.get_watermarks(conn, nid)}


@router.get("/压规")
def rules_get():
    with db() as conn:
        return {"压规": om.get_rules(conn)}


@router.post("/压规")
def rules_set(body: RulesIn):
    with db() as conn:
        cur = om.get_rules(conn)
        cur_tie = om.tie_break_mode(cur)
        # 本拍契约：主排序键固定 oom_score，旁读与候选同回；
        # 任何把主键改走的“半截改键”写入一律 400，且先校验后写库，不产生部分更新。
        if body.sort_key is not None and body.sort_key != om.PRIMARY_SORT_KEY:
            raise HTTPException(
                400,
                f"排序键固定为 {om.PRIMARY_SORT_KEY}；同分打破请切换 tie_break(rss|started_at)",
            )
        if body.tie_break is not None and body.tie_break not in om.TIE_BREAKS:
            raise HTTPException(400, "tie_break 只允许 'rss' 或 'started_at'")
        next_tie = body.tie_break if body.tie_break is not None else cur_tie
        next_sort = body.sort_key if body.sort_key is not None else cur["sort_key"]
        # 冻结下禁止改键（主键或同分打破听法都不行）；解冻本身不受限。
        if cur.get("frozen") == "是" and (next_sort != cur["sort_key"] or next_tie != cur_tie):
            raise HTTPException(409, "压规已冻结，禁止改排序键/同分打破听法")
        fields = {
            "trigger_score": body.trigger_score if body.trigger_score is not None else cur["trigger_score"],
            "sort_key": next_sort,
            "tie_break": next_tie,
            "allow_kill": body.allow_kill if body.allow_kill is not None else cur["allow_kill"],
            "throttle_only": body.throttle_only if body.throttle_only is not None else cur["throttle_only"],
            "frozen": body.frozen if body.frozen is not None else cur["frozen"],
        }
        conn.execute(
            "UPDATE rules SET trigger_score=?, sort_key=?, tie_break=?, allow_kill=?, throttle_only=?, frozen=? WHERE id=1",
            (fields["trigger_score"], fields["sort_key"], fields["tie_break"],
             fields["allow_kill"], fields["throttle_only"], fields["frozen"]),
        )
        om.add_event(conn, om.active_node_id(conn), "改压规", str(fields))
        return {"压规": om.get_rules(conn)}


@router.get("/杀迹")
def events_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            "SELECT * FROM events WHERE node_id=? ORDER BY id DESC LIMIT 50", (nid,)
        ).fetchall()
        return {"节点": nid, "杀迹": [row_dict(r) for r in rows]}


@router.get("/半压")
def inflight_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            "SELECT * FROM inflight WHERE node_id=? ORDER BY id DESC LIMIT 30", (nid,)
        ).fetchall()
        return {"节点": nid, "半压": [row_dict(r) for r in rows]}


@router.post("/半压")
def inflight_open(body: InflightIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        p = om.get_pressure(conn, nid)
        conn.execute(
            "INSERT INTO inflight(node_id, kind, target, state, score_at_start, at) VALUES (?,?,?,?,?,?)",
            (nid, body.kind, body.target, "进行中", float(p.get("score") or 0), now()),
        )
        om.add_event(conn, nid, "半压开", body.target)
        return {"结果": "成功"}


@router.post("/半压/收口")
def inflight_finish(body: InflightFinishIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        row = conn.execute(
            "SELECT * FROM inflight WHERE id=? AND node_id=?", (body.id, nid)
        ).fetchone()
        if not row:
            raise HTTPException(404, "半压行不存在")
        state = "完成" if body.success else "失败"
        conn.execute("UPDATE inflight SET state=? WHERE id=?", (state, body.id))
        om.add_event(conn, nid, "半压收", f"{body.id}|{state}")
        return {"结果": state}


@router.get("/对读")
def verify_get():
    with db() as conn:
        nid = om.active_node_id(conn)
        om.refresh_verify(conn, nid)
        rows = conn.execute(
            "SELECT * FROM verify_proj WHERE node_id=? ORDER BY id", (nid,)
        ).fetchall()
        return {"节点": nid, "投影": [row_dict(r) for r in rows], "压感": om.get_pressure(conn, nid)}


@router.get("/急释")
def reclaim_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            "SELECT * FROM reclaim_log WHERE node_id=? ORDER BY id DESC LIMIT 30", (nid,)
        ).fetchall()
        return {"节点": nid, "急释": [row_dict(r) for r in rows]}


@router.post("/急释")
def reclaim_do(body: ReclaimIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        freed = abs(int(body.freed_mb))
        om.bump_pressure(conn, nid, -freed)
        conn.execute(
            "INSERT INTO reclaim_log(node_id, freed_mb, result, at) VALUES (?,?,?,?)",
            (nid, freed, "成功", now()),
        )
        om.add_event(conn, nid, "急释", f"-{freed}MB")
        om.refresh_verify(conn, nid)
        return {"结果": "成功", "释放": freed, "压感": om.get_pressure(conn, nid)}


@router.get("/节点")
def nodes_list():
    with db() as conn:
        rows = conn.execute("SELECT * FROM nodes ORDER BY id").fetchall()
        return {"节点": [row_dict(r) for r in rows], "当前": om.active_node_id(conn)}


@router.post("/节点/切换")
def nodes_switch(body: NodeIn):
    with db() as conn:
        row = conn.execute("SELECT id FROM nodes WHERE id=?", (body.node_id,)).fetchone()
        if not row:
            raise HTTPException(404, "节点不存在")
        conn.execute("UPDATE nodes SET active='否'")
        conn.execute("UPDATE nodes SET active='是' WHERE id=?", (body.node_id,))
        om.add_event(conn, body.node_id, "切节点", str(body.node_id))
        om.refresh_verify(conn, body.node_id)
        return {"当前": body.node_id}
