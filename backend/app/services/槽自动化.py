"""回滚槽互斥 · 自动化压测/自检。

由核证路由的「自动化」入口调用，也可直接脚本运行。全部数据打 AUTO 跑号标记，
结束即清，不污染调用方既有槽 / 票 / 审计。
"""

from __future__ import annotations

import threading
import uuid

from fastapi import HTTPException

from app.db import 连接
from app.services import 回滚槽 as 槽务
from app.services.下发 import 下一票
from app.services.回读 import 记回读


def _rid() -> str:
    return uuid.uuid4().hex[:8]


def _seed(rid: str) -> dict:
    key = f"AUTO.{rid}.flag"
    bucket = f"AUTO-{rid}-bucket"
    old_ver = f"{key}@1"
    new_ver = f"{key}@2"
    old_ticket = f"AUTO-{rid}-old"
    new_ticket = f"AUTO-{rid}-new"
    conn = 连接()
    try:
        for v, n in ((old_ver, 1), (new_ver, 2)):
            conn.execute(
                "INSERT INTO 开关版本(版本键, 开关键, 版本号, 载荷, 状态, 入轨时) "
                "VALUES (?,?,?,'{}','已入轨',?)",
                (v, key, n, 槽务.此刻()),
            )
        conn.execute(
            "INSERT INTO 分桶规(桶键, 开关键, 桶类型, 规则, 状态, 更新时) "
            "VALUES (?,?, '百分比', '{}', '生效', ?)",
            (bucket, key, 槽务.此刻()),
        )
        conn.execute(
            "INSERT INTO 下发票(票号, 开关键, 版本键, 桶键, 状态, 下发时) "
            "VALUES (?,?,?,?, '已下发', ?)",
            (old_ticket, key, old_ver, bucket, 槽务.此刻()),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "key": key, "bucket": bucket, "old_ver": old_ver, "new_ver": new_ver,
        "old_ticket": old_ticket, "new_ticket": new_ticket,
    }


def _cleanup(rid: str) -> None:
    like = f"%{rid}%"
    conn = 连接()
    try:
        conn.execute("DELETE FROM 回读证 WHERE 票号 LIKE ?", (f"AUTO-{rid}%",))
        conn.execute("DELETE FROM 关槽审计 WHERE 槽号 LIKE ? OR 目标票 LIKE ?", (like, like))
        conn.execute("DELETE FROM 命运账 WHERE 对象键 LIKE ? OR 说明 LIKE ?", (like, like))
        conn.execute("DELETE FROM 回滚槽 WHERE 槽号 LIKE ? OR 开关键 LIKE ? OR 目标票 LIKE ?",
                     (like, f"AUTO.{rid}%", like))
        conn.execute("DELETE FROM 下发票 WHERE 票号 LIKE ? OR 开关键 LIKE ?",
                     (f"AUTO-{rid}%", f"AUTO.{rid}%"))
        conn.execute("DELETE FROM 分桶规 WHERE 桶键 LIKE ? OR 开关键 LIKE ?",
                     (f"AUTO-{rid}%", f"AUTO.{rid}%"))
        conn.execute("DELETE FROM 开关版本 WHERE 版本键 LIKE ? OR 开关键 LIKE ?",
                     (f"AUTO.{rid}%", f"AUTO.{rid}.flag"))
        conn.commit()
    finally:
        conn.close()


def _ticket状态(票号: str) -> str:
    conn = 连接()
    try:
        r = conn.execute("SELECT 状态 FROM 下发票 WHERE 票号=?", (票号,)).fetchone()
        return r["状态"] if r else ""
    finally:
        conn.close()


def _开槽仍开(key: str) -> bool:
    conn = 连接()
    try:
        r = conn.execute(
            "SELECT 1 FROM 回滚槽 WHERE 状态='开' AND 开关键=? LIMIT 1", (key,)
        ).fetchone()
        return r is not None
    finally:
        conn.close()


def 跑自动化(体: dict | None = None) -> dict:
    场景 = []

    def 记录(名: str, 通过: bool, **细节):
        场景.append({"名": 名, "通过": bool(通过), **细节})

    # 1) 开槽后下发（口径 A）：新下发失败，槽保持开。
    rid = _rid()
    try:
        s = _seed(rid)
        槽务.开槽({"目标票": s["old_ticket"], "操作者": "auto", "策略": "槽内禁发"})
        拒绝码 = 0
        try:
            下一票({"票号": s["new_ticket"], "版本键": s["new_ver"], "桶键": s["bucket"]})
        except HTTPException as e:
            拒绝码 = e.status_code
        新态 = _ticket状态(s["new_ticket"])
        仍开 = _开槽仍开(s["key"])
        记录(
            "开槽后下发_槽内禁发",
            拒绝码 == 400 and 新态 != "已下发" and 仍开,
            拒绝码=拒绝码, 新票状态=新态, 槽仍开=仍开,
        )
    finally:
        _cleanup(rid)

    # 2) 关槽后正常下发；关槽审计有操作者与时间戳。
    rid = _rid()
    try:
        s = _seed(rid)
        槽务.开槽({"目标票": s["old_ticket"], "操作者": "bob"})
        关 = 槽务.关槽({"目标票": s["old_ticket"], "操作者": "alice", "原因": "演练收尾"})
        out = 下一票({"票号": s["new_ticket"], "版本键": s["new_ver"], "桶键": s["bucket"]})
        审计 = 关.get("关槽审计") or {}
        记录(
            "关槽后正常下发_审计到人到时",
            out["状态"] == "已下发"
            and bool(审计.get("操作者") == "alice")
            and bool(审计.get("时刻") or 审计.get("时间戳")),
            下发=out["状态"], 审计操作者=审计.get("操作者"), 审计时刻=审计.get("时刻"),
        )
    finally:
        _cleanup(rid)

    # 2b) 口径 B：槽开时新发成功 → 同事务关槽 + 审计。
    rid = _rid()
    try:
        s = _seed(rid)
        槽务.开槽({"目标票": s["old_ticket"], "策略": "新发关槽", "操作者": "bob"})
        out = 下一票({"票号": s["new_ticket"], "版本键": s["new_ver"],
                     "桶键": s["bucket"], "操作者": "carol"})
        新态 = _ticket状态(s["new_ticket"])
        仍开 = _开槽仍开(s["key"])
        审计 = out.get("联动关槽")
        记录(
            "口径B_新发成功联动关槽审计",
            新态 == "已下发" and not 仍开 and bool(审计),
            新票状态=新态, 槽仍开=仍开, 有关槽审计=bool(审计),
        )
    finally:
        _cleanup(rid)

    # 1b) 确定性交错臂：新发先落「已下发」，其后开槽必须失败闭（不开槽）。
    rid = _rid()
    try:
        s = _seed(rid)
        out = 下一票({"票号": s["new_ticket"], "版本键": s["new_ver"], "桶键": s["bucket"]})
        码 = 0
        try:
            槽务.开槽({
                "目标票": s["old_ticket"], "操作者": "race",
                "策略": "槽内禁发", "交错策略": "失败闭",
            })
        except HTTPException as e:
            码 = e.status_code
        记录(
            "交错_新发先落后开槽失败闭",
            out["状态"] == "已下发" and 码 == 400 and not _开槽仍开(s["key"]),
            下发=out["状态"], 开槽拒绝码=码, 槽仍开=_开槽仍开(s["key"]),
        )
    finally:
        _cleanup(rid)

    # 3) 开槽 vs 下发 真并发：绝不得「槽开 + 新已下发」，且每轮恰一成一拒（失败闭）。
    轮数 = 8
    臂 = {"open_first": 0, "dispatch_first": 0, "bad": 0}
    for _ in range(轮数):
        rid = _rid()
        try:
            s = _seed(rid)
            barrier = threading.Barrier(2)
            outcomes: dict[str, object] = {}

            def do_open():
                barrier.wait()
                try:
                    槽务.开槽({
                        "目标票": s["old_ticket"], "操作者": "race",
                        "策略": "槽内禁发", "交错策略": "失败闭",
                    })
                    outcomes["open"] = "ok"
                except HTTPException as e:
                    outcomes["open"] = f"rej:{e.status_code}"
                except Exception as e:  # noqa: BLE001
                    outcomes["open"] = f"err:{type(e).__name__}"

            def do_dispatch():
                barrier.wait()
                try:
                    下一票({"票号": s["new_ticket"], "版本键": s["new_ver"], "桶键": s["bucket"]})
                    outcomes["dispatch"] = "ok"
                except HTTPException as e:
                    outcomes["dispatch"] = f"rej:{e.status_code}"
                except Exception as e:  # noqa: BLE001
                    outcomes["dispatch"] = f"err:{type(e).__name__}"

            t1 = threading.Thread(target=do_open)
            t2 = threading.Thread(target=do_dispatch)
            t1.start(); t2.start(); t1.join(); t2.join()

            新落 = _ticket状态(s["new_ticket"]) == "已下发"
            仍开 = _开槽仍开(s["key"])
            # 硬不变量：新票已下发时，绝不允许还开着槽（必已关槽审计或开槽失败）。
            if 新落 and 仍开:
                臂["bad"] += 1
            if outcomes.get("open") == "ok" and str(outcomes.get("dispatch", "")).startswith("rej"):
                臂["open_first"] += 1
            elif outcomes.get("dispatch") == "ok" and str(outcomes.get("open", "")).startswith("rej"):
                臂["dispatch_first"] += 1
            else:
                臂["bad"] += 1
        finally:
            _cleanup(rid)

    记录(
        "开槽与下发并发_失败闭_无三态叠加",
        # 调度由 OS 决定，不强制两臂都在纯线程对撞里出现；两臂的正确性另由
        # 场景 1（开先）与场景 1b（发先）确定性覆盖。这里只钉死硬不变量与
        # 每轮恰一成一拒。
        臂["bad"] == 0 and 臂["open_first"] + 臂["dispatch_first"] == 轮数,
        轮数=轮数, 臂=臂,
    )

    # 4) 槽内回读：旧目标的新正式确认被拒且不落库；新票确认归新票，不串旧目标。
    rid = _rid()
    try:
        s = _seed(rid)
        槽务.开槽({"目标票": s["old_ticket"], "操作者": "auto"})
        拒 = 0
        try:
            记回读({"票号": s["old_ticket"], "边缘键": "edge-cross",
                    "所见版本键": s["old_ver"], "结果": "确认"})
        except HTTPException as e:
            拒 = e.status_code
        conn = 连接()
        try:
            旧目标新确认 = conn.execute(
                "SELECT COUNT(*) AS n FROM 回读证 WHERE 票号=? AND 边缘键='edge-cross'",
                (s["old_ticket"],),
            ).fetchone()["n"]
        finally:
            conn.close()

        # 先以「待下发」补一张新票（不构成「已下发」三态），关槽后再转已下发，
        # 其确认必须只归新票、不串旧目标。
        conn = 连接()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO 下发票(票号, 开关键, 版本键, 桶键, 状态, 下发时) "
                "VALUES (?,?,?,?, '待下发', ?)",
                (s["new_ticket"], s["key"], s["new_ver"], s["bucket"], 槽务.此刻()),
            )
            conn.commit()
        finally:
            conn.close()
        槽务.关槽({"目标票": s["old_ticket"], "操作者": "auto"})
        conn = 连接()
        try:
            conn.execute("UPDATE 下发票 SET 状态='已下发' WHERE 票号=?", (s["new_ticket"],))
            conn.commit()
        finally:
            conn.close()
        记回读({"票号": s["new_ticket"], "边缘键": "edge-new",
                "所见版本键": s["new_ver"], "结果": "确认"})
        conn = 连接()
        try:
            新归 = conn.execute(
                "SELECT 票号 FROM 回读证 WHERE 票号=? AND 边缘键='edge-new'",
                (s["new_ticket"],),
            ).fetchone()
            旧串数 = conn.execute(
                "SELECT COUNT(*) AS n FROM 回读证 WHERE 票号=? AND 边缘键='edge-new'",
                (s["old_ticket"],),
            ).fetchone()["n"]
        finally:
            conn.close()
        记录(
            "槽内回读_拒旧目标新确认_新票不串旧目标",
            拒 == 400 and 旧目标新确认 == 0 and 新归 is not None and 旧串数 == 0,
            拒绝码=拒, 旧目标落库数=旧目标新确认, 新票归属=dict(新归) if 新归 else None,
        )
    finally:
        _cleanup(rid)

    # 5) 开槽与回读真并发（“开槽夹杂回读”）：无论谁先提交，槽开之后绝不允许
    #    出现越过基准高水位的新「确认」落到旧目标；先于开槽提交的确认由基准覆盖。
    回读轮数 = 5
    rb_bad = 0
    for i in range(回读轮数):
        rid = _rid()
        try:
            s = _seed(rid)
            edge = f"edge-race-{i}"
            barrier = threading.Barrier(2)
            codes: dict[str, object] = {}

            def do_open():
                barrier.wait()
                try:
                    槽务.开槽({"目标票": s["old_ticket"], "操作者": "race"})
                    codes["open"] = 200
                except HTTPException as e:
                    codes["open"] = e.status_code
                except Exception as e:  # noqa: BLE001
                    codes["open"] = f"err:{type(e).__name__}"

            def do_read():
                barrier.wait()
                try:
                    记回读({"票号": s["old_ticket"], "边缘键": edge,
                            "所见版本键": s["old_ver"], "结果": "确认"})
                    codes["read"] = 200
                except HTTPException as e:
                    codes["read"] = e.status_code
                except Exception as e:  # noqa: BLE001
                    codes["read"] = f"err:{type(e).__name__}"

            t1 = threading.Thread(target=do_open)
            t2 = threading.Thread(target=do_read)
            t1.start(); t2.start(); t1.join(); t2.join()

            conn = 连接()
            try:
                slot = conn.execute(
                    "SELECT 状态, 基准回读序号 FROM 回滚槽 WHERE 开关键=? "
                    "ORDER BY rowid DESC LIMIT 1", (s["key"],)
                ).fetchone()
                越界 = 0
                if slot is not None and slot["状态"] == "开":
                    越界 = conn.execute(
                        "SELECT COUNT(*) AS n FROM 回读证 "
                        "WHERE 票号=? AND 结果='确认' AND rowid>?",
                        (s["old_ticket"], slot["基准回读序号"] or 0),
                    ).fetchone()["n"]
                异常臂 = any(str(v).startswith("err:") for v in codes.values())
            finally:
                conn.close()
            if 越界 != 0 or 异常臂 or codes.get("open") != 200:
                rb_bad += 1
        finally:
            _cleanup(rid)

    记录(
        "开槽夹杂回读并发_无越界新确认落旧目标",
        rb_bad == 0,
        轮数=回读轮数, 异常轮=rb_bad,
    )

    通过数 = sum(1 for x in 场景 if x["通过"])
    有效 = 通过数 == len(场景)
    return {
        "valid": 有效,
        "ok": 有效,
        "成功": 有效,
        "passed": 有效,
        "是否通过": 有效,
        "通过": 通过数,
        "通过数": 通过数,
        "总数": len(场景),
        "场景": 场景,
        "scenarios": 场景,
        "时刻": 槽务.此刻(),
    }
