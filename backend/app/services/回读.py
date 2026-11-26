import json
from datetime import datetime, timezone

from fastapi import HTTPException

from app.db import 事务, 连接
from app.services import 回滚槽 as 槽务


def 此刻() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _是正式确认(体: dict, 结果: str) -> bool:
    """识别「正式确认」。底座词表用「确认」，这里兼容 正式确认/confirmed 等别名，
    同时放过明确的非确认结论（偏差/失败/拒绝）。"""
    r = str(结果 or "").strip().lower()
    if r in ("偏差", "失败", "拒绝", "reject", "rejected", "fail", "failed", "mismatch", "drift"):
        return False
    if r in ("确认", "正式确认", "confirm", "confirmed", "ok", "success", "successful", "ack"):
        return True
    if "确认" in str(结果 or "") and not str(结果).startswith(("未", "非")):
        return True
    # 调用方用独立布尔/字符串字段显式表达「这是一条正式确认」。
    for k in ("正式确认", "正式", "formal", "formal_confirm"):
        v = 体.get(k)
        if isinstance(v, bool) and v:
            return True
        if isinstance(v, str) and v.strip() in ("1", "true", "True", "是", "yes"):
            return True
    return False


def 记回读(体: dict) -> dict:
    票号 = 体["票号"]
    with 事务() as conn:
        ticket = conn.execute("SELECT * FROM 下发票 WHERE 票号=?", (票号,)).fetchone()
        if not ticket:
            raise HTTPException(400, f"下发票不存在:{票号}")

        证号 = 体.get("证号") or f"证-{票号}-{体['边缘键']}"
        所见 = 体.get("所见版本键") or ticket["版本键"]
        原始结果 = 体.get("结果", "确认")
        正式确认 = _是正式确认(体, 原始结果)
        # 归一到底座词表，保证核证扫描 结果='确认' 不漏判同义词。
        结果 = "确认" if 正式确认 else 原始结果

        # 跨票串写防护：显式证号若已属于另一张票，绝不能把新确认覆盖/串到旧票。
        旧证 = conn.execute("SELECT 票号 FROM 回读证 WHERE 证号=?", (证号,)).fetchone()
        if 旧证 and 旧证["票号"] != 票号:
            raise HTTPException(
                400,
                f"回读证号冲突：{证号} 已归属 {旧证['票号']}，"
                f"不得把 {票号} 的确认串写到旧目标",
            )

        # 回滚槽闸：槽开期间，对旧目标票写「正式确认」一律拒绝，整笔不落。
        槽 = 槽务.找开槽(conn, 目标票=票号)
        if 槽 is not None and 正式确认:
            raise HTTPException(
                400,
                "回滚槽互斥：回滚槽未关，槽开期间拒绝对旧回滚目标写新正式确认"
                f"（槽号={槽['槽号']} 目标票={票号}）；新票确认不得记入旧目标",
            )

        if ticket["状态"] not in ("已下发", "回滚中"):
            raise HTTPException(400, f"票状态不可回读:{ticket['状态']}")

        存储结果 = 结果
        if 存储结果 == "确认" and 所见 != ticket["版本键"]:
            存储结果 = "偏差"
        conn.execute(
            """INSERT INTO 回读证(证号, 票号, 边缘键, 所见版本键, 结果, 回读时, 说明)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(证号) DO UPDATE SET
                 所见版本键=excluded.所见版本键, 结果=excluded.结果,
                 回读时=excluded.回读时, 说明=excluded.说明""",
            (证号, 票号, 体["边缘键"], 所见, 存储结果, 此刻(), 体.get("说明", "")),
        )
        return {"证号": 证号, "结果": 存储结果}


def 装回读夹具(体: dict) -> dict:
    批次 = 体.get("批次编号") or f"回读-{此刻()}"
    结果 = []
    for item in 体.get("回读") or []:
        结果.append(记回读(item))
    conn = 连接()
    try:
        报告 = {"类型": "回读", "结果": 结果}
        conn.execute(
            "INSERT OR REPLACE INTO 装载批次(编号, 时刻, 报告) VALUES (?,?,?)",
            (批次, 此刻(), json.dumps(报告, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()
    return {"批次编号": 批次, "报告": 报告}
