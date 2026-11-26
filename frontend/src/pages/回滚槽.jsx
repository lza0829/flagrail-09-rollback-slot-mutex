import React, { useCallback, useEffect, useState } from "react";
import { get, post, errDetail } from "../api.js";

function 灯({ on, none }) {
  const cls = none ? "无" : on ? "开" : "关";
  const 字 = none ? "无槽" : on ? "槽开" : "槽关";
  return (<span><span className={"灯 " + cls} />{字}</span>);
}

export default function 回滚槽() {
  const [票, set票] = useState([]);
  const [槽列, set槽列] = useState([]);
  const [审计列, set审计列] = useState([]);
  const [核, set核] = useState(null);
  const [目标票, set目标票] = useState("");
  const [探测票, set探测票] = useState("");
  const [操作者, set操作者] = useState("回滚页");
  const [策略, set策略] = useState("槽内禁发");
  const [回滚票号, set回滚票号] = useState("");
  const [信, set信] = useState({ kind: "", text: "" });
  const [自动, set自动] = useState(null);
  const [忙, set忙] = useState(false);

  const 刷核证 = useCallback(async (target, probe) => {
    const q = new URLSearchParams();
    if (target) q.set("目标票", target);
    if (probe) q.set("新票号", probe);
    const qs = q.toString();
    set核(await get(`/核证${qs ? `?${qs}` : ""}`));
  }, []);

  const 刷 = useCallback(async () => {
    const [t, s, a] = await Promise.all([
      get("/下发票"), get("/回滚槽/列表"), get("/关槽审计"),
    ]);
    set票(t);
    set槽列(s.回滚槽 || s.items || s || []);
    set审计列(a.关槽审计 || a.items || a || []);
    await 刷核证(目标票, 探测票);
  }, [目标票, 探测票, 刷核证]);

  useEffect(() => { 刷().catch((e) => set信({ kind: "败", text: errDetail(e) })); }, []); // eslint-disable-line

  async function 动作(fn, ok) {
    set忙(true); set信({ kind: "", text: "" });
    try {
      const r = await fn();
      set信({ kind: "通", text: typeof ok === "function" ? ok(r) : ok });
      await 刷();
    } catch (e) {
      set信({ kind: "败", text: errDetail(e) });
      // 即使被互斥拒绝，也刷新核证，让「槽仍开 / 新票未落」独立探测量上墙。
      try { await 刷核证(目标票, 探测票); } catch { /* ignore */ }
    } finally {
      set忙(false);
    }
  }

  async function 跑自动化() {
    set忙(true); set自动(null); set信({ kind: "", text: "" });
    try {
      const r = await post("/自动化", {});
      set自动(r);
      set信({ kind: r.valid ? "通" : "败", text: r.valid ? `自动化全部通过 ${r.通过}/${r.总数}` : "自动化存在未过场景" });
      await 刷();
    } catch (e) {
      set信({ kind: "败", text: errDetail(e) });
    } finally {
      set忙(false);
    }
  }

  const audit = 核?.关槽审计;

  return (
    <div>
      <h1 className="题">回滚页 · 回滚槽互斥</h1>
      <p className="述">
        回滚演练槽未关又发新灰度时，边缘回读会串到旧回滚目标。开槽 / 关槽 / 下发 / 命运审计同成败；
        开槽与下发交错一律失败闭。核证四件：<b>槽开关 · 目标票 · 关槽审计 · valid</b>。
      </p>

      <div className="表单">
        <label>核证目标票
          <select value={目标票} onChange={(e) => set目标票(e.target.value)}>
            <option value="">（最近槽 / 全局）</option>
            {票.map((t) => <option key={t.票号} value={t.票号}>{t.票号} · {t.状态}</option>)}
          </select>
        </label>
        <label>探测新票号（独立于槽开关）
          <input value={探测票} onChange={(e) => set探测票(e.target.value)} placeholder="新发确实票号" />
        </label>
        <div className="动作">
          <button className="次" onClick={() => 刷().catch((e) => set信({ kind: "败", text: errDetail(e) }))}>刷新核证</button>
          <button className="信" disabled={忙} onClick={跑自动化}>跑互斥自动化 / 压测</button>
        </div>
      </div>

      {信.text && <div className={"横幅" + (信.kind === "通" ? "通" : "败")}>{信.text}</div>}

      {核 && (
        <div className="核证格">
          <div className="核证卡">
            <div className="k">valid（全局无违例）</div>
            <div className="v"><span className={"徽章 " + (核.valid ? "通" : "败")}>{核.valid ? "true" : "false"}</span></div>
          </div>
          <div className="核证卡">
            <div className="k">槽开关</div>
            <div className="v"><灯 on={核.槽开关} none={核.槽状态 === "无"} />{String(核.槽开关)}</div>
          </div>
          <div className="核证卡">
            <div className="k">目标票</div>
            <div className="v mono" style={{ fontSize: ".82rem" }}>{核.目标票 || "—"}</div>
          </div>
          <div className="核证卡">
            <div className="k">新发已落（独立探测）</div>
            <div className="v">
              <span className={"徽章 " + (核.新发已落 ? "通" : "信")}>{String(核.新发已落)}</span>
              <span className="细" style={{ marginLeft: ".4rem" }}>{核.新发状态 || "无票"}</span>
            </div>
          </div>
          <div className="核证卡" style={{ gridColumn: "span 2" }}>
            <div className="k">关槽审计</div>
            <div className="v" style={{ fontSize: ".82rem" }}>
              {audit
                ? <span>#{audit.编号} · 操作者 <b>{audit.操作者}</b> · {audit.时刻 || audit.时间戳}{audit.关联票号 ? ` · 关联 ${audit.关联票号}` : ""}</span>
                : "null（槽开或无槽）"}
            </div>
          </div>
        </div>
      )}

      {核?.违例?.length > 0 && (
        <div className="横幅败">
          <b>核证违例：</b>
          {核.违例.map((v, i) => <div key={i}>· {v}</div>)}
        </div>
      )}

      <h2 className="题" style={{ fontSize: "1.15rem" }}>① 回滚下发票（同事务自动开槽）</h2>
      <div className="表单">
        <label>要回滚的票号
          <select value={回滚票号} onChange={(e) => set回滚票号(e.target.value)}>
            <option value="">（选择下发票）</option>
            {票.map((t) => <option key={t.票号} value={t.票号}>{t.票号} · {t.状态}</option>)}
          </select>
        </label>
        <label>操作者<input value={操作者} onChange={(e) => set操作者(e.target.value)} /></label>
        <div className="动作">
          <button className="焰" disabled={忙 || !回滚票号}
            onClick={() => 动作(
              () => post("/回滚", { 票号: 回滚票号, 操作者 }),
              (r) => `已回滚 ${r.票号}，同命运开槽 ${r.槽号 || "（既有槽）"}`,
            )}>回滚并开槽</button>
        </div>
      </div>

      <h2 className="题" style={{ fontSize: "1.15rem" }}>② 手动开槽 / 关槽</h2>
      <div className="表单">
        <label>目标票
          <select value={目标票} onChange={(e) => set目标票(e.target.value)}>
            <option value="">（选择下发票）</option>
            {票.map((t) => <option key={t.票号} value={t.票号}>{t.票号} · {t.状态}</option>)}
          </select>
        </label>
        <label>互斥口径
          <select value={策略} onChange={(e) => set策略(e.target.value)}>
            <option value="槽内禁发">A · 槽内禁发（新发被拒，槽保持开）</option>
            <option value="新发关槽">B · 新发关槽（新发成功并同事务关槽审计）</option>
          </select>
        </label>
        <div className="动作">
          <button disabled={忙 || !目标票}
            onClick={() => 动作(() => post("/回滚槽/开槽", { 目标票, 操作者, 策略 }), "已开槽")}>开槽</button>
          <button className="信" disabled={忙 || !目标票}
            onClick={() => 动作(() => post("/回滚槽/关槽", { 目标票, 操作者 }), "已关槽并写审计")}>关槽</button>
        </div>
      </div>

      {自动 && (
        <div style={{ margin: ".6rem 0 1.2rem" }}>
          <h2 className="题" style={{ fontSize: "1.05rem" }}>自动化场景（{自动.通过}/{自动.总数}）</h2>
          {自动.场景.map((s, i) => (
            <div className="场景" key={i}>
              <span className={"徽章 " + (s.通过 ? "通" : "败")}>{s.通过 ? "PASS" : "FAIL"}</span>
              <span className="名">{s.名}</span>
              <span className="细">{s.轮数 ? `轮数 ${s.轮数} · ` : ""}{s.臂 ? JSON.stringify(s.臂) : ""}</span>
            </div>
          ))}
        </div>
      )}

      <h2 className="题" style={{ fontSize: "1.15rem" }}>物化回滚槽</h2>
      {!槽列.length ? <div className="空态">尚无回滚槽</div> : (
        <table>
          <thead><tr><th>槽号</th><th>目标票</th><th>开关键</th><th>策略</th><th>状态</th><th>开槽操作者</th><th>关槽操作者</th></tr></thead>
          <tbody>{槽列.map((s) => (
            <tr key={s.槽号}>
              <td className="mono">{s.槽号}</td><td>{s.目标票}</td><td>{s.开关键}</td><td>{s.策略}</td>
              <td><span className={"徽章 " + (s.状态 === "开" ? "败" : "通")}>{s.状态} · {String(!!s.槽开关)}</span></td>
              <td>{s.开槽操作者}</td><td>{s.关槽操作者 || "—"}</td>
            </tr>
          ))}</tbody>
        </table>
      )}

      <h2 className="题" style={{ fontSize: "1.15rem", marginTop: "1.4rem" }}>关槽审计</h2>
      {!审计列.length ? <div className="空态">尚无关槽审计行</div> : (
        <table>
          <thead><tr><th>#</th><th>槽号</th><th>目标票</th><th>操作者</th><th>时刻</th><th>原因</th><th>关联票</th></tr></thead>
          <tbody>{审计列.map((a) => (
            <tr key={a.编号}><td>{a.编号}</td><td className="mono">{a.槽号}</td><td>{a.目标票}</td>
              <td><b>{a.操作者}</b></td><td className="mono">{a.时刻 || a.时间戳}</td>
              <td>{a.原因}</td><td>{a.关联票号 || "—"}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}
