import React, { useEffect, useState } from "react";
import { api } from "../api";

const TIE_OPTIONS = [
  { value: "rss", label: "听 RSS：同分 RSS 更大者居首" },
  { value: "started_at", label: "听启动先后：同分启动更早者居首" },
];

export default function Rules() {
  const [data, setData] = useState(null);
  const [trigger, setTrigger] = useState(85);
  const [tieBreak, setTieBreak] = useState("rss");
  const [err, setErr] = useState("");
  const load = () =>
    api("/压规")
      .then((d) => {
        setData(d);
        const r = d.压规 || {};
        setTrigger(r.trigger_score);
        setTieBreak(r.tie_break || "rss");
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);
  const patch = async (body) => {
    try {
      setErr("");
      await api("/压规", { method: "POST", body: JSON.stringify(body) });
      load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  const r = data?.压规 || {};
  const tieLabel = TIE_OPTIONS.find((o) => o.value === (r.tie_break || "rss"))?.label || r.tie_break;
  return (
    <div>
      <h1>压规</h1>
      <p className="lead">触发分、主排序键、同分打破听法、是否允许处决、冻结。主排序键本拍固定 oom_score。</p>
      {err && <div className="err">{err}</div>}
      <div className="grid">
        <div className="card">
          <h2>触发分</h2>
          <div className="metric">{r.trigger_score ?? "-"}</div>
        </div>
        <div className="card">
          <h2>主排序键（旁读固定）</h2>
          <div className="metric" style={{ fontSize: 20 }}>{r.sort_key || "-"}</div>
          <div className="muted" style={{ marginTop: 6 }}>候选页与本页同回，不接受半截改走</div>
        </div>
        <div className="card">
          <h2>同分打破听法（一次一种）</h2>
          <div className="metric" style={{ fontSize: 16, lineHeight: 1.5 }}>{tieLabel}</div>
        </div>
        <div className="card">
          <h2>允许处决</h2>
          <div className="metric">{r.allow_kill || "-"}</div>
        </div>
        <div className="card">
          <h2>冻结</h2>
          <div className="metric">{r.frozen || "-"}</div>
        </div>
      </div>
      <div className="row">
        <input type="number" value={trigger} onChange={(e) => setTrigger(e.target.value)} />
        <select value={tieBreak} onChange={(e) => setTieBreak(e.target.value)}>
          {TIE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>
        <button className="primary" onClick={() => patch({ trigger_score: Number(trigger), tie_break: tieBreak })}>
          写入触发分与打破听法
        </button>
        <button onClick={() => patch({ frozen: r.frozen === "是" ? "否" : "是" })}>
          {r.frozen === "是" ? "解冻" : "冻结"}
        </button>
        <button
          onClick={() =>
            patch({ allow_kill: r.allow_kill === "是" ? "否" : "是", throttle_only: r.allow_kill === "是" ? "是" : "否" })
          }
        >
          切换仅限流
        </button>
        <button onClick={load}>刷新</button>
      </div>
      <div className="muted" style={{ marginTop: 4 }}>
        冻结期间改排序键或改打破听法会被拒绝（409）；提交非 oom_score 主键会被拒绝（400）且不产生部分更新。
      </div>
      <div className="card" style={{ marginTop: 12 }}>
        <h2>节点切换</h2>
        <div className="row">
          <button className="ghost" onClick={() => api("/节点/切换", { method: "POST", body: JSON.stringify({ node_id: 1 }) }).then(load)}>
            主节点
          </button>
          <button className="ghost" onClick={() => api("/节点/切换", { method: "POST", body: JSON.stringify({ node_id: 2 }) }).then(load)}>
            备节点
          </button>
        </div>
      </div>
    </div>
  );
}
