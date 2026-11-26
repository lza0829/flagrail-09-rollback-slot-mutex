import React, { useEffect, useState } from "react";
import { get, post, postFixture, errDetail } from "../api.js";

export default function 下发票() {
  const [rows, setRows] = useState([]);
  const [槽, set槽] = useState(null);
  const [讯, set讯] = useState({ kind: "", text: "" });
  const [票号, set票号] = useState("");
  const [版本键, set版本键] = useState("");
  const [桶键, set桶键] = useState("");

  const 刷 = async () => {
    const [t, s] = await Promise.all([get("/下发票"), get("/回滚槽").catch(() => null)]);
    setRows(t);
    set槽(s);
  };
  useEffect(() => { 刷().catch((e) => set讯({ kind: "败", text: errDetail(e) })); }, []);

  const 槽开 = 槽 && 槽.状态 === "开";

  async function 下发() {
    set讯({ kind: "", text: "" });
    try {
      const r = await post("/下发", { 票号, 版本键, 桶键 });
      set讯({
        kind: "通",
        text: `已下发 ${r.票号}（${r.状态}${r.幂等 ? "·幂等" : ""}）` +
          (r.联动关槽 ? `；口径B：同事务关槽并写审计 #${r.联动关槽.编号}（${r.联动关槽.操作者}）` : ""),
      });
      await 刷();
    } catch (e) {
      // 槽内禁发：400 整笔拒绝，槽保持开——这里把闭失败原因原样上墙。
      set讯({ kind: "败", text: "下发被拒（失败闭）：" + errDetail(e) });
      try { set槽(await get("/回滚槽")); } catch { /* ignore */ }
    }
  }

  return (
    <div>
      <h1 className="题">下发票</h1>
      <p className="述">版本对分桶的一次灰度下发。票号幂等；成功后版本态变「灰度中」。槽开期间同 scope 新发受互斥闸拦截。</p>

      {槽开 && (
        <div className="横幅警">
          ⚠ 回滚槽未关：目标票 <b>{槽.目标票}</b>（{槽.策略}）。
          {槽.策略 === "新发关槽"
            ? " 当前口径 B：新发成功将同事务关槽并写审计。"
            : " 当前口径 A「槽内禁发」：新发将被整笔拒绝，槽保持开。"}
        </div>
      )}
      {讯.text && <div className={"横幅" + (讯.kind === "通" ? "通" : "败")}>{讯.text}</div>}

      <div className="表单">
        <label>票号（可空=自动）<input value={票号} onChange={(e) => set票号(e.target.value)} placeholder="票-版本-桶" /></label>
        <label>版本键<input value={版本键} onChange={(e) => set版本键(e.target.value)} placeholder="checkout.new_tax@3" /></label>
        <label>桶键<input value={桶键} onChange={(e) => set桶键(e.target.value)} placeholder="checkout.new_tax-gray10" /></label>
        <div className="动作"><button onClick={下发}>发新灰度票</button></div>
      </div>

      <div className="行">
        <button onClick={async () => { await postFixture("下发样例"); await 刷(); set讯({ kind: "通", text: "已灌下发样例" }); }}>灌下发样例</button>
        <button className="次" onClick={() => 刷()}>刷新</button>
      </div>

      {!rows.length ? <div className="空态">尚无下发票（需先入轨+分桶）</div> : (
        <table>
          <thead><tr><th>票号</th><th>版本键</th><th>桶键</th><th>状态</th><th>下发时</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.票号}>
              <td><a href="#" onClick={(e) => { e.preventDefault(); set票号(r.票号); set版本键(r.版本键); set桶键(r.桶键); }}>{r.票号}</a></td>
              <td>{r.版本键}</td><td>{r.桶键}</td>
              <td><span className="徽章 通">{r.状态}</span></td><td>{r.下发时}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}
