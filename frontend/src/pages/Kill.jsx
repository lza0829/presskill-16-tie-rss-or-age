import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Kill() {
  const [data, setData] = useState(null);
  const [cands, setCands] = useState([]);
  const [procId, setProcId] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      setErr("");
      const [k, c] = await Promise.all([api("/处决"), api("/候选")]);
      setData(k);
      const list = c.候选 || [];
      setCands(list);
      // 下拉默认钉在候选同口径的第一个可杀进程；若已选进程被处决消失，则回落到新首位。
      const aliveIds = new Set(list.map((x) => String(x.id)));
      const firstKill = list.find((x) => x.可杀 === "是")?.id || list[0]?.id;
      setProcId((cur) => (cur && aliveIds.has(cur) ? cur : firstKill ? String(firstKill) : ""));
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  useEffect(() => {
    load();
  }, []);

  const runKill = async (path, body, label) => {
    try {
      setErr("");
      setMsg("");
      setBusy(true);
      const r = await api(path, { method: "POST", body: JSON.stringify(body) });
      const who = r.进程 ? `${r.结果} · ${r.进程}` : `${r.结果}`;
      const first = r.首位名 ? ` · 候选首位=${r.首位名}（听法 ${r.打破听法}）` : "";
      setMsg(`${label}回执：${who} · 压感分 ${r.压感分}${first}`);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const submitSelected = () => runKill("/处决", { proc_id: Number(procId) }, "选中处决");
  const submitFirst = () => runKill("/处决/首位", {}, "按首位处决");

  return (
    <div>
      <h1>处决</h1>
      <p className="lead">
        对候选下达处决。“按首位处决”与候选页共用同一排序口径，回执进程必须就是同分打破推出的首位；
        受护、冻结、仅限流都会挡回执。
      </p>
      {err && <div className="err">{err}</div>}
      {msg && <div className="muted" style={{ margin: "6px 0", color: "var(--frost2)" }}>{msg}</div>}
      <div className="row">
        <select value={procId} onChange={(e) => setProcId(e.target.value)}>
          {cands.map((c) => (
            <option key={c.id} value={c.id}>
              {c.id} {c.name} · 分{c.oom_score} · RSS{c.rss_mb} · 启{c.started_at}
            </option>
          ))}
        </select>
        <button className="primary" onClick={submitFirst} disabled={busy}>
          按首位下达同分处决
        </button>
        <button onClick={submitSelected} disabled={busy || !procId}>
          处决所选
        </button>
        <button onClick={load}>刷新</button>
      </div>
      <div className="card">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>进程</th>
              <th>灰签</th>
              <th>结果</th>
              <th>压感分</th>
              <th>时刻</th>
            </tr>
          </thead>
          <tbody>
            {(data?.回执 || []).map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td>
                <td>{r.proc_name}</td>
                <td>{r.tag ? <span className="tag-gray">{r.tag}</span> : <span className="muted">—</span>}</td>
                <td className={String(r.result).startsWith("成功") ? "ok" : "bad"}>{r.result}</td>
                <td>{r.score_seen}</td>
                <td>{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
