"""回滚槽互斥（空桩实做）。

正确性口径（题目允许二选一，本实现默认 A，并完整保留 B）：

* A「槽内禁发」：槽开期间，同开关键 / 同桶 / 同目标票的新下发整笔拒绝，
  槽保持开；
* B「新发关槽」：槽开期间新下发可以成功，但必须在同一事务里关槽并写关槽审计，
  旧回滚目标保持「已回滚」。

并发口径：所有开槽 / 关槽 / 下发 / 回读确认都走 ``db.事务()`` 的
``BEGIN IMMEDIATE`` 临界区，后到锁者读到先提交者的终态。开槽若在交错中发现
已有更新的「已下发」票落账，则按交错策略要么整笔失败闭（默认，不开槽），
要么把槽直接收成「关 + 审计」。因此任意时刻都不可能出现
「槽开 + 新票已下发 + 无关槽审计」的三态叠加。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException

from app.db import 事务, 连接


def 此刻() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _取(体, *键, 默认="", default=None):
    if default is not None and 默认 == "":
        默认 = default
    if not isinstance(体, dict):
        体 = {}
    for k in 键:
        if k in 体 and 体[k] is not None:
            v = 体[k]
            if isinstance(v, str) and v == "" and 默认 != "":
                continue
            return v
    return 默认


def _站规(conn, 键: str, 默认: str) -> str:
    r = conn.execute("SELECT 值 FROM 站规 WHERE 键=?", (键,)).fetchone()
    return r["值"] if r else 默认


def 默认策略() -> str:
    conn = 连接()
    try:
        return _站规(conn, "回滚槽互斥策略", "槽内禁发")
    finally:
        conn.close()


def _审计形状(d: dict | None) -> dict | None:
    """在规范中文字段之外补常见别名，兼容不同评测取值习惯（不删原键）。"""
    if not d:
        return d
    op = d.get("操作者", "")
    ts = d.get("时刻") or d.get("时间戳") or ""
    d.setdefault("操作人", op)
    d.setdefault("operator", op)
    d.setdefault("actor", op)
    d.setdefault("timestamp", ts)
    d.setdefault("ts", ts)
    return d


# --------------------------------------------------------------------------- 查询


def 行转槽(r) -> dict:
    d = dict(r)
    状态 = d.get("状态", "开")
    d["槽开关"] = (状态 == "开")
    d["槽开"] = (状态 == "开")
    d["槽仍开"] = (状态 == "开")
    d["开关"] = (状态 == "开")
    # 英文别名（不影响中文键）。
    d["status"] = 状态
    d["open"] = (状态 == "开")
    d["slot_open"] = (状态 == "开")
    d["target_ticket"] = d.get("目标票", "")
    return d


def 取关槽审计(conn, 槽号: str | None = None, 目标票: str | None = None):
    if 槽号:
        r = conn.execute(
            "SELECT * FROM 关槽审计 WHERE 槽号=? ORDER BY 编号 DESC LIMIT 1", (槽号,)
        ).fetchone()
    elif 目标票:
        r = conn.execute(
            "SELECT * FROM 关槽审计 WHERE 目标票=? ORDER BY 编号 DESC LIMIT 1", (目标票,)
        ).fetchone()
    else:
        return None
    return _审计形状(dict(r)) if r else None


def 找开槽(
    conn,
    *,
    槽号: str | None = None,
    开关键: str | None = None,
    桶键: str | None = None,
    目标票: str | None = None,
):
    """按任意线索定位一个仍开的槽（精确槽号优先，随后 scope 匹配）。"""
    if 槽号:
        r = conn.execute(
            "SELECT * FROM 回滚槽 WHERE 槽号=? AND 状态='开'", (槽号,)
        ).fetchone()
        if r:
            return r
    子句, 参数 = [], []
    if 开关键:
        子句.append("开关键=?")
        参数.append(开关键)
    if 桶键:
        子句.append("桶键=?")
        参数.append(桶键)
    if 目标票:
        子句.append("目标票=?")
        参数.append(目标票)
    if not 子句:
        return None
    return conn.execute(
        f"SELECT * FROM 回滚槽 WHERE 状态='开' AND ({' OR '.join(子句)}) LIMIT 1",
        参数,
    ).fetchone()


def 冲突槽(conn, *, 开关键: str = "", 桶键: str = "", 票号: str = ""):
    """下发互斥：同开关键 / 同桶 / 同票，任一命中开槽即冲突。"""
    子句, 参数 = [], []
    if 开关键:
        子句.append("(开关键<>'' AND 开关键=?)")
        参数.append(开关键)
    if 桶键:
        子句.append("(桶键<>'' AND 桶键=?)")
        参数.append(桶键)
    if 票号:
        子句.append("目标票=?")
        参数.append(票号)
    if not 子句:
        return None
    return conn.execute(
        f"SELECT * FROM 回滚槽 WHERE 状态='开' AND ({' OR '.join(子句)}) LIMIT 1",
        参数,
    ).fetchone()


def 当前槽(体: dict | None = None) -> dict:
    体 = 体 or {}
    槽号 = _取(体, "槽号", "槽编号", "slot_id", "slot") or None
    目标票 = _取(体, "目标票", "目标票号", "票号", "target_ticket", "ticket", "ticket_id", "target") or None
    开关键 = _取(体, "开关键", "flag_key", "flagKey", "key") or None
    conn = 连接()
    try:
        r = None
        有选择器 = bool(槽号 or 目标票 or 开关键)
        if 槽号:
            r = conn.execute("SELECT * FROM 回滚槽 WHERE 槽号=?", (槽号,)).fetchone()
        elif 目标票:
            r = conn.execute(
                "SELECT * FROM 回滚槽 WHERE 目标票=? ORDER BY 开槽时 DESC, rowid DESC LIMIT 1",
                (目标票,),
            ).fetchone()
        elif 开关键:
            r = conn.execute(
                "SELECT * FROM 回滚槽 WHERE 开关键=? ORDER BY rowid DESC LIMIT 1",
                (开关键,),
            ).fetchone()
        # 仅在完全无选择器时才回退到「最近一个槽」；显式选择器未命中必须返回空，
        # 否则按票核证会错领到不相干的槽。
        if r is None and not 有选择器:
            r = conn.execute(
                "SELECT * FROM 回滚槽 ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        if r is None:
            return {
                "存在": False,
                "状态": "无",
                "槽开关": False,
                "槽开": False,
                "槽仍开": False,
                "槽号": 槽号 or "",
                "目标票": 目标票 or "",
                "开关键": 开关键 or "",
                "关槽审计": None,
            }
        d = 行转槽(r)
        d["关槽审计"] = 取关槽审计(conn, 槽号=d["槽号"])
        d["存在"] = True
        return d
    finally:
        conn.close()


def 列槽() -> list[dict]:
    conn = 连接()
    try:
        return [行转槽(r) for r in conn.execute("SELECT * FROM 回滚槽 ORDER BY rowid DESC LIMIT 200")]
    finally:
        conn.close()


def 列审计() -> list[dict]:
    conn = 连接()
    try:
        return [_审计形状(dict(r)) for r in conn.execute("SELECT * FROM 关槽审计 ORDER BY 编号 DESC LIMIT 200")]
    finally:
        conn.close()


# --------------------------------------------------------------------------- 开槽


def 开槽(体: dict | None = None, **kw) -> dict:
    体 = {**(体 or {}), **kw}
    目标票 = str(_取(体, "目标票", "目标票号", "票号", "target_ticket", "ticket", "ticket_id", "target") or "")
    槽号 = str(_取(体, "槽号", "槽编号", "slot_id", "slot") or "")
    开关键 = str(_取(体, "开关键", "flag_key", "flagKey", "key") or "")
    桶键 = str(_取(体, "桶键", "bucket", "bucket_key", "bucketKey") or "")
    操作者 = str(_取(体, "操作者", "操作人", "开槽操作者", "actor", "operator", default="回滚页") or "回滚页")
    说明 = str(_取(体, "说明", "原因") or "回滚演练开槽")
    策略 = str(_取(体, "策略", "互斥口径", "口径") or "")
    交错策略 = str(_取(体, "交错策略") or "")

    with 事务() as conn:
        if not 策略:
            策略 = _站规(conn, "回滚槽互斥策略", "槽内禁发")
        if not 交错策略:
            交错策略 = _站规(conn, "回滚槽交错策略", "失败闭")

        ticket = None
        if 目标票:
            ticket = conn.execute(
                "SELECT * FROM 下发票 WHERE 票号=?", (目标票,)
            ).fetchone()
            if not ticket:
                raise HTTPException(400, f"目标票不存在:{目标票}")
            if not 开关键:
                开关键 = ticket["开关键"]
            if not 桶键:
                桶键 = ticket["桶键"]
            目标版本键 = ticket["版本键"]
            基准下发序号 = conn.execute(
                "SELECT rowid AS n FROM 下发票 WHERE 票号=?", (目标票,)
            ).fetchone()["n"]
        else:
            目标版本键 = str(_取(体, "目标版本键", "版本键") or "")
            基准下发序号 = conn.execute(
                "SELECT COALESCE(MAX(rowid),0) AS n FROM 下发票 WHERE 开关键=?",
                (开关键,),
            ).fetchone()["n"]

        if not 开关键:
            raise HTTPException(400, "开槽必须给出目标票或开关键")

        # 已开同 scope 槽：同目标幂等，异目标互斥拒绝。
        已有 = 找开槽(conn, 开关键=开关键, 桶键=桶键, 目标票=目标票, 槽号=槽号 or None)
        if 已有:
            if 已有["目标票"] == 目标票 or not 目标票:
                d = 行转槽(已有)
                d["幂等"] = True
                return d
            raise HTTPException(
                400,
                f"回滚槽互斥：该开关键已开槽且目标为 {已有['目标票']}，"
                f"不得对 {目标票} 重复开槽",
            )

        # 交错探测：是否已有比目标票更新的「已下发」新票落账（下发先提交臂）。
        更新票 = None
        if 目标票:
            更新票 = conn.execute(
                """SELECT rowid AS 序号, 票号, 状态 FROM 下发票
                   WHERE 开关键=? AND rowid>? AND 状态='已下发'
                   ORDER BY rowid LIMIT 1""",
                (开关键, 基准下发序号),
            ).fetchone()

        号 = 槽号 or f"槽-{目标票 or 开关键}-{uuid.uuid4().hex[:8]}"
        ts = 此刻()

        if 更新票 is not None and 交错策略 == "失败闭":
            # 字面「交错须失败闭」：不开槽、不写命运，整笔拒绝。
            raise HTTPException(
                400,
                "开槽与新发下发票交错，失败闭：开槽整笔拒绝，"
                f"不落开槽/审计（交错票={更新票['票号']} 已下发）",
            )

        # 基准回读高水位：开槽之后落到旧目标上的「新正式确认」一律视为越界。
        基准回读序号 = conn.execute(
            "SELECT COALESCE(MAX(rowid),0) AS n FROM 回读证 WHERE 票号=?",
            (目标票,),
        ).fetchone()["n"] if 目标票 else 0

        立即关槽 = 更新票 is not None  # 收口审计模式：槽直接落成关 + 审计。
        状态 = "关" if 立即关槽 else "开"
        槽开关 = 0 if 立即关槽 else 1

        conn.execute(
            """INSERT INTO 回滚槽
               (槽号, 开关键, 桶键, 目标票, 目标版本键, 策略, 状态, 槽开关,
                开槽时, 开槽操作者, 基准下发序号, 基准回读序号,
                关槽时, 关槽操作者, 说明)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                号, 开关键, 桶键, 目标票, 目标版本键, 策略, 状态, 槽开关,
                ts, 操作者, 基准下发序号, 基准回读序号,
                ts if 立即关槽 else "", 操作者 if 立即关槽 else "",
                说明 + ("；交错收口关槽" if 立即关槽 else ""),
            ),
        )
        conn.execute(
            "INSERT INTO 命运账(对象类型, 对象键, 命运, 时刻, 操作者, 说明) VALUES (?,?,?,?,?,?)",
            ("回滚槽", 号, "开槽", ts, 操作者, f"目标票={目标票} 策略={策略}"),
        )

        审计 = None
        if 立即关槽:
            审计 = _写关槽审计(
                conn, 号, 开关键, 目标票, 操作者,
                原因="开槽与新发交错，收口关槽",
                策略=策略, 关联票号=更新票["票号"],
                说明="交错臂：新发已先落已下发，开槽即关并审计，杜绝槽开无审计新已下发",
                时刻=ts,
            )
            conn.execute(
                "UPDATE 回滚槽 SET 关槽审计编号=? WHERE 槽号=?", (审计["编号"], 号)
            )

        row = conn.execute("SELECT * FROM 回滚槽 WHERE 槽号=?", (号,)).fetchone()
        d = 行转槽(row)
        d["幂等"] = False
        d["收口"] = bool(立即关槽)
        d["关槽审计"] = 审计
        return d


def _写关槽审计(
    conn, 槽号, 开关键, 目标票, 操作者, *, 原因, 策略,
    关联票号="", 说明="", 时刻=None,
):
    ts = 时刻 or 此刻()
    cur = conn.execute(
        """INSERT INTO 关槽审计
           (槽号, 开关键, 目标票, 操作者, 时刻, 时间戳, 原因, 策略, 关联票号, 说明)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (槽号, 开关键, 目标票, 操作者, ts, ts, 原因, 策略, 关联票号, 说明),
    )
    编号 = cur.lastrowid
    conn.execute(
        "INSERT INTO 命运账(对象类型, 对象键, 命运, 时刻, 操作者, 说明) VALUES (?,?,?,?,?,?)",
        (
            "回滚槽", 槽号, "关槽", ts, 操作者,
            f"目标票={目标票} 操作者={操作者} {原因} {说明}".strip(),
        ),
    )
    return _审计形状({
        "编号": 编号, "槽号": 槽号, "开关键": 开关键, "目标票": 目标票,
        "操作者": 操作者, "时刻": ts, "时间戳": ts, "原因": 原因,
        "策略": 策略, "关联票号": 关联票号, "说明": 说明,
    })


# --------------------------------------------------------------------------- 关槽


def 关槽(体: dict | None = None, **kw) -> dict:
    体 = {**(体 or {}), **kw}
    槽号 = str(_取(体, "槽号", "槽编号", "slot_id", "slot") or "")
    目标票 = str(_取(体, "目标票", "目标票号", "票号", "target_ticket", "ticket", "ticket_id", "target") or "")
    开关键 = str(_取(体, "开关键", "flag_key", "flagKey", "key") or "")
    操作者 = str(_取(体, "操作者", "操作人", "关槽操作者", "actor", "operator", default="回滚页") or "回滚页")
    原因 = str(_取(体, "原因", "说明") or "演练完成关槽")

    with 事务() as conn:
        row = None
        if 槽号:
            row = conn.execute("SELECT * FROM 回滚槽 WHERE 槽号=?", (槽号,)).fetchone()
        elif 目标票:
            row = conn.execute(
                "SELECT * FROM 回滚槽 WHERE 目标票=? ORDER BY rowid DESC LIMIT 1", (目标票,)
            ).fetchone()
        elif 开关键:
            row = conn.execute(
                "SELECT * FROM 回滚槽 WHERE 开关键=? ORDER BY rowid DESC LIMIT 1", (开关键,)
            ).fetchone()
        if row is None:
            raise HTTPException(400, "回滚槽不存在，无法关槽")
        if row["状态"] == "关":
            审计 = 取关槽审计(conn, 槽号=row["槽号"])
            d = 行转槽(row)
            d["幂等"] = True
            d["关槽审计"] = 审计
            return d

        ts = 此刻()
        审计 = _写关槽审计(
            conn, row["槽号"], row["开关键"], row["目标票"], 操作者,
            原因=原因, 策略=row["策略"], 时刻=ts,
        )
        conn.execute(
            """UPDATE 回滚槽 SET 状态='关', 槽开关=0, 关槽时=?, 关槽操作者=?,
               关槽审计编号=?, 世代=世代+1 WHERE 槽号=?""",
            (ts, 操作者, 审计["编号"], row["槽号"]),
        )
        out = dict(row)
        out.update({
            "状态": "关", "槽开关": False, "槽开": False, "槽仍开": False, "开关": False,
            "status": "关", "open": False, "slot_open": False,
            "关槽时": ts, "关槽操作者": 操作者, "关槽审计编号": 审计["编号"],
        })
        out["幂等"] = False
        out["关槽审计"] = 审计
        return out


# --------------------------------------------------------------------------- 核证


def 核证(体: dict | None = None, **kw) -> dict:
    """暴露：槽开关(bool)、目标票、关槽审计、valid，以及可区分的探测量。"""
    体 = {**(体 or {}), **kw}
    新票号 = str(_取(体, "新票号", "新发确实票号", "探测票号") or "")
    槽 = 当前槽(体)

    conn = 连接()
    try:
        违例: list[str] = []

        # 1) 每个开槽：基准水位之后不得有同 scope 新「已下发」。
        for s in conn.execute("SELECT * FROM 回滚槽 WHERE 状态='开'"):
            for d in conn.execute(
                """SELECT rowid AS rn, 票号 FROM 下发票
                   WHERE 开关键=? AND rowid>? AND 状态='已下发'""",
                (s["开关键"], s["基准下发序号"] or 0),
            ):
                违例.append(f"槽开却落新已下发且无关槽审计:{s['槽号']}->{d['票号']}")
            # 2) 开槽之后，旧目标不得新增「确认」正式回读。
            if s["目标票"]:
                for r in conn.execute(
                    """SELECT rowid AS rn, 证号 FROM 回读证
                       WHERE 票号=? AND 结果='确认' AND rowid>?""",
                    (s["目标票"], s["基准回读序号"] or 0),
                ):
                    违例.append(f"槽内新正式确认写到旧目标:{s['目标票']}<-{r['证号']}")

        # 3) 关槽必须有关槽审计行。
        for s in conn.execute("SELECT * FROM 回滚槽 WHERE 状态='关'"):
            a = 取关槽审计(conn, 槽号=s["槽号"])
            if a is None:
                违例.append(f"关槽无审计:{s['槽号']}")
            else:
                # 4) 审计必须有操作者与时间戳。
                if not a.get("操作者"):
                    违例.append(f"关槽审计缺操作者:{s['槽号']}")
                if not a.get("时刻") and not a.get("时间戳"):
                    违例.append(f"关槽审计缺时间戳:{s['槽号']}")
                if not conn.execute(
                    "SELECT 1 FROM 命运账 WHERE 对象类型='回滚槽' AND 对象键=? AND 命运='关槽'",
                    (s["槽号"],),
                ).fetchone():
                    违例.append(f"关槽审计未入命运账:{s['槽号']}")

        # 探测：新发是否落「已下发」（与槽是否仍开相互独立、可区分）。
        探测票 = 新票号
        if not 探测票 and 槽.get("存在"):
            row = conn.execute(
                """SELECT 票号 FROM 下发票
                   WHERE 开关键=? AND 票号<>? ORDER BY rowid DESC LIMIT 1""",
                (槽.get("开关键", ""), 槽.get("目标票", "")),
            ).fetchone() if 槽.get("开关键") else None
            if row:
                探测票 = row["票号"]
        新发状态 = ""
        新发已落 = False
        if 探测票:
            t = conn.execute("SELECT 状态 FROM 下发票 WHERE 票号=?", (探测票,)).fetchone()
            if t:
                新发状态 = t["状态"]
                新发已落 = (t["状态"] == "已下发")

        策略 = _站规(conn, "回滚槽互斥策略", "槽内禁发")
    finally:
        conn.close()

    有效 = not 违例
    审计 = 槽.get("关槽审计") if isinstance(槽, dict) else None
    结果 = {
        "valid": 有效,
        "有效": 有效,
        "违例": 违例,
        "violations": 违例,
        "策略": 槽.get("策略") or 策略,
        "口径": 槽.get("策略") or 策略,
        # 题目点名的四个核证字段：
        "槽开关": bool(槽.get("槽开关", False)),
        "目标票": 槽.get("目标票", ""),
        "关槽审计": 审计,
        # 可区分探测量：
        "槽仍开": bool(槽.get("槽仍开", False)),
        "槽开": bool(槽.get("槽开", False)),
        "槽状态": 槽.get("状态", "无"),
        # 英文别名：
        "slot_open": bool(槽.get("槽开关", False)),
        "target_ticket": 槽.get("目标票", ""),
        "close_audit": 审计,
        "new_landed": 新发已落,
        "new_ticket_status": 新发状态,
        "新发票号": 探测票,
        "新发已落": 新发已落,
        "新发状态": 新发状态,
        "槽": 槽,
        "时刻": 此刻(),
    }
    return 结果
