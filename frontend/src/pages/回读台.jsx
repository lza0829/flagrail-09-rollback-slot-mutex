import React, { useEffect, useState } from "react";
import { get, post, postFixture, errDetail } from "../api.js";

export default function 回读台() {
  const [rows, setRows] = useState([]);
  const [票, set票] = useState([]);
  const [槽, set槽] = useState(null);
  const [讯, set讯] = useState({ kind: "", text: "" });
  const [票号, set票号] = useState("");
  const [边缘键, set边缘键] = useState("edge-a");
  const [所见, set所见] = useState("");
  const [结果, set结果] = useState("确认");

  const 刷 = async () => {
    const [r, t] = await Promise.all([get("/回读证"), get("/下发票")]);
    setRows(r); set票(t);
  };
  useEffect(() => { 刷().catch((e) => set讯({ kind: "败", text: errDetail(e) })); }, []);

  async function 选票(v) {
    set票号(v); set槽(null);
    if (!v) return;
    const t = 票.find((x) => x.票号 === v);
    if (t && !所见) set所见(t.版本键);
    try {
      const s = await get(`/回滚槽?目标票=${encodeURIComponent(v)}`);
      set槽(s && s.状态 === "开" ? s : null);
    } catch { set槽(null); }
  }

  async function 写回读() {
    set讯({ kind: "", text: "" });
    try {
      const r = await post("/回读", { 票号, 边缘键, 所见版本键: 所见, 结果 });
      set讯({ kind: "通", text: `已记回读 ${r.证号} → 落库结果 ${r.结果}` });
      await 刷();
    } catch (e) {
      // 槽开期间对旧回滚目标写「正式确认」会被整笔拒绝，绝不落库、不串目标。
      set讯({ kind: "败", text: "回读被拒（整笔不落）：" + errDetail(e) });
    }
  }

  return (
    <div>
      <h1 className="题">回读台</h1>
      <p className="述">边缘对下发票的确认。所见版本与票面不一致 → 记「偏差」。回滚槽未关时，拒绝对旧回滚目标写新的正式确认。</p>

      {槽 && (
        <div className="横幅警">
          ⚠ 该票存在未关回滚槽（{槽.槽号}）。现在对它写「确认」将被拒绝，防止新票确认串到旧回滚目标。
        </div>
      )}
      {讯.text && <div className={"横幅" + (讯.kind === "通" ? "通" : "败")}>{讯.text}</div>}

      <div className="表单">
        <label>下发票
          <select value={票号} onChange={(e) => 选票(e.target.value)}>
            <option value="">（选择票）</option>
            {票.map((t) => <option key={t.票号} value={t.票号}>{t.票号} · {t.状态}</option>)}
          </select>
        </label>
        <label>边缘键<input value={边缘键} onChange={(e) => set边缘键(e.target.value)} /></label>
        <label>所见版本键<input value={所见} onChange={(e) => set所见(e.target.value)} /></label>
        <label>结果
          <select value={结果} onChange={(e) => set结果(e.target.value)}>
            <option value="确认">确认（正式确认）</option>
            <option value="偏差">偏差</option>
            <option value="失败">失败</option>
          </select>
        </label>
        <div className="动作"><button disabled={!票号 || !边缘键} onClick={写回读}>写回读</button></div>
      </div>

      <div className="行">
        <button onClick={async () => { await postFixture("回读样例"); await 刷(); set讯({ kind: "通", text: "已灌回读样例" }); }}>灌回读样例</button>
        <button className="次" onClick={() => 刷()}>刷新</button>
      </div>
      {!rows.length ? <div className="空态">尚无回读证</div> : (
        <table>
          <thead><tr><th>证号</th><th>票号</th><th>边缘</th><th>所见版本</th><th>结果</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.证号}><td>{r.证号}</td><td>{r.票号}</td><td>{r.边缘键}</td>
            <td>{r.所见版本键}</td>
            <td><span className={"徽章 " + (r.结果 === "确认" ? "通" : "败")}>{r.结果}</span></td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}
