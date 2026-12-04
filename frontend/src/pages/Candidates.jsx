import React, { useEffect, useState } from "react";
import { api } from "../api";

const TIE_LABEL = {
  rss: "同分听 RSS：OOM 分相同时 RSS 更大者居首",
  started_at: "同分听启动先后：OOM 分相同时启动时刻更早者居首",
};

export default function Candidates() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [frame, setFrame] = useState(0);
  const load = () =>
    api("/候选")
      .then((d) => {
        setData(d);
        setFrame((f) => f + 1);
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);
  const rules = data?.压规 || {};
  const tie = rules.tie_break || "rss";
  const rows = data?.候选 || [];
  return (
    <div>
      <h1>候选</h1>
      <p className="lead">
        主键恒为 oom_score 降序；OOM 分相同时只听当前一条同分打破规则定首位，受护进程沉底。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="muted" style={{ marginBottom: 10 }}>
        排序键 {rules.sort_key || "-"}（旁读固定主键） · 同分打破：{TIE_LABEL[tie] || tie} ·
        触发分 {rules.trigger_score ?? "-"} · 已刷新第 {frame} 帧
      </div>
      <div className="card">
        <table>
          <thead>
            <tr>
              <th>位次</th>
              <th>ID</th>
              <th>进程名（原文）</th>
              <th>RSS(MB)</th>
              <th>OOM分</th>
              <th>启动时刻</th>
              <th>受护</th>
              <th>可杀</th>
              <th>群组</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={r.id} className={i === 0 ? "row-first" : ""}>
                <td>{i === 0 ? <span className="tag-first">首位</span> : i + 1}</td>
                <td>{r.id}</td>
                <td>{r.name}</td>
                <td className="num">{r.rss_mb}</td>
                <td className="num">{r.oom_score}</td>
                <td className="num mono">{r.started_at || "-"}</td>
                <td>{r.受护}</td>
                <td className={r.可杀 === "是" ? "bad" : "ok"}>{r.可杀}</td>
                <td>{r.group_id}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row">
        <button onClick={load}>刷新候选（下一帧）</button>
      </div>
      <div className="muted" style={{ marginTop: 8, lineHeight: 1.6 }}>
        六格同屏对拍：两名同分进程的 OOM 分、RSS、启动时刻、进程名原文，以及按当前听法推出的首位名，均以上表读数为准；
        连续两帧首位口径不得翻听。
      </div>
    </div>
  );
}
