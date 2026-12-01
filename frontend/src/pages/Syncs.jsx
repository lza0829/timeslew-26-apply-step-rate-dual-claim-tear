import React, { useEffect, useState } from "react";
import { api } from "../api";

const panel_mark_ar26 = true
const panelRead_ar26 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Syncs() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [sources, setSources] = useState([]);
  const [deviceId, setDeviceId] = useState(1);
  const [sourceId, setSourceId] = useState(1);
  const [mode, setMode] = useState("缓变");
  const [focusId, setFocusId] = useState(0);
  const [detail, setDetail] = useState(null);
  const [err, setErr] = useState("");
  const load = () => Promise.all([api("/校时单"), api("/设备"), api("/源钟")]).then(([a, b, c]) => { setRows(a); setDevices(b); setSources(c); if (b[0]) setDeviceId(b[0].id); if (c[0]) setSourceId(c[0].id); }).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  // 校时单详情：目标、当前本地钟、剩余，与拧表回执/对读剩余同源。
  const openDetail = async (t) => {
    try {
      const [d, runs, view] = await Promise.all([api(`/设备/${t.device_id}`), api("/拧表"), api("/对读")]);
      const mine = runs.filter((r) => r.ticket_id === t.id);
      const rem = (view["剩余旁读"] || []).find((r) => r.ticket_id === t.id);
      setFocusId(t.id);
      setDetail({ ticket: t, device: d, runs: mine, remain: rem });
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  return (
    <div>
      <h1>校时单</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="row">
          <select value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}>{devices.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
          <select value={sourceId} onChange={(e) => setSourceId(Number(e.target.value))}>{sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
          <select value={mode} onChange={(e) => setMode(e.target.value)}><option>缓变</option><option>步进</option></select>
          <button className="primary" onClick={() => api("/校时单", { method: "POST", body: JSON.stringify({ device_id: deviceId, source_id: sourceId, mode }) }).then(load).catch((e) => setErr(String(e.message || e)))}>开校时单</button>
        </div>
      </div>
      <table style={{ marginTop: "1rem" }}>
        <thead><tr><th>ID</th><th>设备</th><th>模式</th><th>状态</th><th>目标ms</th><th>动作</th></tr></thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id} className={focusId === t.id ? "focus-row" : ""}>
              <td>{t.id}</td><td>{t.device_id}</td><td>{t.mode}</td><td>{t.status}</td><td>{t.target_ms}</td>
              <td className="row">
                <button onClick={() => openDetail(t)}>详情</button>
                <button disabled={t.status !== "在途"} onClick={() => api(`/校时单/${t.id}/收口`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}>收口</button>
                <button className="warn" disabled={t.status !== "在途"} onClick={() => api(`/校时单/${t.id}/失败回滚`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}>回滚</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {detail && (
        <div className="card" style={{ marginTop: "1rem" }}>
          <h2>单#{detail.ticket.id} 详情</h2>
          <div className="mono">目标 {detail.ticket.target_ms} ms · 本地 {detail.device.local_ms} ms · 剩余 {detail.remain ? detail.remain.remain_ms : detail.ticket.target_ms - detail.device.local_ms} ms</div>
          <div className="mono muted" style={{ marginTop: "0.3rem" }}>本单拧步 {detail.runs.length} 条，累计 delta {detail.runs.reduce((s, r) => s + (r.delta_ms || 0), 0)} ms</div>
          <table style={{ marginTop: "0.6rem" }}>
            <thead><tr><th>步</th><th>速率</th><th>上限</th><th>请求</th><th>delta</th><th>剩余后</th><th>受限</th></tr></thead>
            <tbody>{detail.runs.map((r) => <tr key={r.id}><td>{r.id}</td><td>{r.rate_ppm}</td><td>{r.cap_ms ?? "—"}</td><td>{r.request_ms ?? "—"}</td><td>{r.delta_ms ?? "—"}</td><td>{r.remain_after_ms ?? r.remain_ms}</td><td>{r.bound_by ?? "—"}</td></tr>)}</tbody>
          </table>
        </div>
      )}
      {err && <div className="err">{err}</div>}
    </div>
  );
}
