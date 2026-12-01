import React, { useEffect, useState } from "react";
import { api } from "../api";

const panel_mark_ar26 = true
const panelRead_ar26 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Rules() {
  const [rules, setRules] = useState(null);
  const [rate, setRate] = useState("");
  const [tick, setTick] = useState("");
  const [err, setErr] = useState("");
  const load = () =>
    api("/钟规")
      .then((r) => {
        setRules(r);
        setRate(String(r.slew_rate_ppm));
        setTick(String(r.slew_tick_ms));
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);
  const patch = (body) =>
    api("/钟规", { method: "PATCH", body: JSON.stringify(body) })
      .then(load)
      .catch((e) => setErr(String(e.message || e)));
  if (!rules) return <div><h1>钟规</h1>{err && <div className="err">{err}</div>}</div>;
  return (
    <div>
      <h1>钟规</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="mono">默认模式 {rules.default_mode}</div>
        <div className="mono">步进阈值 {rules.step_threshold_ms} ms</div>
        <div className="mono">写戳跟随 {rules.stamp_follow}</div>
      </div>

      <div className="card" style={{ marginTop: "0.8rem" }}>
        <h2>缓变拧速</h2>
        <div className="mono">本步上限 = floor(速率ppm × 步长窗口ms ÷ 1e6) = <b>{rules.slew_cap_ms} ms</b></div>
        <div className="row">
          <label className="mono">
            速率 ppm{" "}
            <input type="number" min="1" value={rate} onChange={(e) => setRate(e.target.value)} style={{ width: "7rem" }} />
          </label>
          <label className="mono">
            步长窗口 ms{" "}
            <input type="number" min="1" value={tick} onChange={(e) => setTick(e.target.value)} style={{ width: "9rem" }} />
          </label>
          <button
            className="primary"
            onClick={() => patch({ slew_rate_ppm: Number(rate), slew_tick_ms: Number(tick) })}
          >
            保存速率
          </button>
        </div>
        <p className="muted" style={{ margin: "0.55rem 0 0" }}>
          速率只是本步天花板：请求小于上限按请求拧，请求大于上限截到上限；拧表回执的 delta 按此单一口径可核。
        </p>
      </div>

      <div className="row">
        <button onClick={() => patch({ stamp_follow: rules.stamp_follow === "跟新钟" ? "跟旧钟" : "跟新钟" })}>切换写戳跟随</button>
        <button onClick={() => patch({ default_mode: rules.default_mode === "缓变" ? "步进" : "缓变" })}>切换默认模式</button>
      </div>
      {err && <div className="err">{err}</div>}
    </div>
  );
}
