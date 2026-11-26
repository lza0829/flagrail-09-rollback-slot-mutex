from datetime import datetime, timezone

from fastapi import HTTPException

from app.db import 事务, 连接
from app.services import 回滚槽 as 槽务


def 此刻() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def 回滚票(体: dict) -> dict:
    票号 = 体["票号"]
    操作者 = str(体.get("操作者") or 体.get("操作人") or "回滚页")
    自动开槽 = 体.get("开槽", True)
    with 事务() as conn:
        ticket = conn.execute("SELECT * FROM 下发票 WHERE 票号=?", (票号,)).fetchone()
        if not ticket:
            raise HTTPException(400, f"下发票不存在:{票号}")
        if ticket["状态"] == "已回滚":
            return {"票号": 票号, "状态": "已回滚", "幂等": True}

        ts = 此刻()
        说明 = 体.get("说明", "灰度回滚")
        conn.execute("UPDATE 下发票 SET 状态='已回滚' WHERE 票号=?", (票号,))
        conn.execute(
            "UPDATE 开关版本 SET 状态='已回滚' WHERE 版本键=?",
            (ticket["版本键"],),
        )
        conn.execute(
            "INSERT INTO 命运账(对象类型, 对象键, 命运, 时刻, 操作者, 说明) VALUES (?,?,?,?,?,?)",
            ("下发票", 票号, "回滚", ts, 操作者, 说明),
        )
        conn.execute(
            "INSERT INTO 命运账(对象类型, 对象键, 命运, 时刻, 操作者, 说明) VALUES (?,?,?,?,?,?)",
            ("开关版本", ticket["版本键"], "回滚", ts, 操作者, "随票回滚"),
        )

        槽号 = None
        if 自动开槽:
            已有 = 槽务.找开槽(conn, 目标票=票号, 开关键=ticket["开关键"], 桶键=ticket["桶键"])
            if 已有 is not None and 已有["目标票"] == 票号:
                槽号 = 已有["槽号"]
            else:
                策略 = 体.get("策略") or 槽务._站规(conn, "回滚槽互斥策略", "槽内禁发")
                槽号 = f"槽-{票号}"
                # 极端情况下同名历史槽已关：补短后缀避免主键撞。
                if conn.execute("SELECT 1 FROM 回滚槽 WHERE 槽号=?", (槽号,)).fetchone():
                    槽号 = f"槽-{票号}-{__import__('uuid').uuid4().hex[:6]}"
                基准下发序号 = conn.execute(
                    "SELECT rowid AS n FROM 下发票 WHERE 票号=?", (票号,)
                ).fetchone()["n"]
                基准回读序号 = conn.execute(
                    "SELECT COALESCE(MAX(rowid),0) AS n FROM 回读证 WHERE 票号=?", (票号,)
                ).fetchone()["n"]
                conn.execute(
                    """INSERT INTO 回滚槽
                       (槽号, 开关键, 桶键, 目标票, 目标版本键, 策略, 状态, 槽开关,
                        开槽时, 开槽操作者, 基准下发序号, 基准回读序号, 说明)
                       VALUES (?,?,?,?,?,?, '开', 1, ?,?,?,?,?)""",
                    (
                        槽号, ticket["开关键"], ticket["桶键"], 票号, ticket["版本键"],
                        策略, ts, 操作者, 基准下发序号, 基准回读序号,
                        "回滚同事务自动开槽",
                    ),
                )
                conn.execute(
                    "INSERT INTO 命运账(对象类型, 对象键, 命运, 时刻, 操作者, 说明) VALUES (?,?,?,?,?,?)",
                    ("回滚槽", 槽号, "开槽", ts, 操作者, f"回滚 {票号} 同事务开槽"),
                )
        return {"票号": 票号, "状态": "已回滚", "幂等": False, "槽号": 槽号}


def 失效版本(体: dict) -> dict:
    conn = 连接()
    try:
        版本键 = 体["版本键"]
        ver = conn.execute("SELECT * FROM 开关版本 WHERE 版本键=?", (版本键,)).fetchone()
        if not ver:
            raise HTTPException(400, f"版本不存在:{版本键}")
        conn.execute("UPDATE 开关版本 SET 状态='已失效' WHERE 版本键=?", (版本键,))
        conn.execute(
            "UPDATE 下发票 SET 状态='已失效' WHERE 版本键=? AND 状态='已下发'",
            (版本键,),
        )
        conn.execute(
            "INSERT INTO 命运账(对象类型, 对象键, 命运, 时刻, 说明) VALUES (?,?,?,?,?)",
            ("开关版本", 版本键, "失效", 此刻(), 体.get("说明", "版本失效")),
        )
        conn.commit()
        return {"版本键": 版本键, "状态": "已失效"}
    finally:
        conn.close()
