export async function get(path) {
  const r = await fetch(`/api${path}`);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
export async function post(path, body) {
  const r = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
export async function postFixture(name) {
  const r = await fetch(`/api/装载/夹具?名=${encodeURIComponent(name)}`, { method: "POST" });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

// post() 在非 2xx 时把整段响应体放进 Error.message；这里抽出中文 detail。
export function errDetail(e) {
  const msg = (e && e.message) || String(e);
  try {
    const j = JSON.parse(msg);
    if (j && j.detail) return typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
  } catch {
    /* 不是 JSON，原样返回 */
  }
  return msg;
}
