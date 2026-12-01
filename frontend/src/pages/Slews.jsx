import React, { useEffect, useState } from "react";
import { api } from "../api";

const panel_mark_ar26 = true
const panelRead_ar26 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Slews() {
  const [rows, setRows] = useState([]);
  const [tickets, setTickets] = useState([]);
  const [rules, setRules] = useState(null);
  const [tid, setTid] = useState(0);
  const [applyMs, setApplyMs] = useState(500);
  const [err, setErr] = useState("");
  const load = () =>
    Promise.all([api("/拧表"), api("/校时单"), api("/钟规")])
      .then(([a, b, c]) => {
        setRows(a);
        setRules(c);
        const open = b.filter((x) => x.status === "在途" && x.mode === "缓变");
        setTickets(open);
        setTid((cur) => (open.some((x) => x.id === cur) ? cur : open[0]?.id || 0));
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);
  const tick = () =>
    api(`/拧表/${tid}`, { method: "POST", body: JSON.stringify({ apply_ms: Number(applyMs) }) })
      .then(load)
      .catch((e) => setErr(String(e.message || e)));
  const cap = rules?.slew_cap_ms;
  const preview =
    rules == null
      ? "—"
      : Math.min(Math.abs(Number(applyMs) || 0), cap);
  return (
    <div>
      <h1>拧表轨</h1>
      <p className="muted">
        缓变模式：delta = min(请求 apply, 速率换算上限, 剩余)。速率上限{" "}
        <span className="mono">{cap ?? "—"} ms</span>。
      </p>
      <div className="row" style={{ marginTop: "0.8rem" }}>
        <select value={tid} onChange={(e) => setTid(Number(e.target.value))}>
          {tickets.map((t) => (
            <option key={t.id} value={t.id}>单#{t.id} · 设备{t.device_id}</option>
          ))}
        </select>
        <label className="mono">
          请求 apply_ms{" "}
          <input
            type="number"
            min="0"
            value={applyMs}
            onChange={(e) => setApplyMs(e.target.value)}
            style={{ width: "7rem" }}
          />
        </label>
        <button className="primary" disabled={!tid} onClick={tick}>拧表</button>
        <span className="mono muted">本步预计 ≤ {preview} ms</span>
      </div>
      <table style={{ marginTop: "1rem" }}>
        <thead>
          <tr>
            <th>ID</th><th>单</th><th>速率ppm</th><th>上限</th><th>请求</th>
            <th>delta</th><th>剩余前</th><th>剩余后</th><th>受限</th><th>口径</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.id}</td>
              <td>{r.ticket_id}</td>
              <td>{r.rate_ppm}</td>
              <td>{r.cap_ms ?? "—"}</td>
              <td>{r.request_ms ?? "—"}</td>
              <td><b>{r.delta_ms ?? "—"}</b></td>
              <td>{r.remain_before_ms ?? "—"}</td>
              <td>{r.remain_after_ms ?? r.remain_ms}</td>
              <td>{r.bound_by ?? "—"}</td>
              <td className="muted">{r.delta_source ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {err && <div className="err">{err}</div>}
    </div>
  );
}
