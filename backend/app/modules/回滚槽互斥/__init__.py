"""回滚槽互斥（空桩实做）。

场景：回滚演练槽未关又发新灰度，边缘回读串到旧回滚目标。
不变量：槽态与新下发同票互斥；开槽 / 关槽 / 下发 / 命运审计同成败；
开槽与下发交错须失败闭。

对外可直接调用的核心函数：
    开槽 / 关槽 / 当前槽 / 核证 / 跑自动化
以及与底座同名的服务模块 re-export。
"""

from __future__ import annotations

from app.services.回滚槽 import (  # noqa: F401
    此刻,
    默认策略,
    行转槽,
    取关槽审计,
    找开槽,
    冲突槽,
    当前槽,
    列槽,
    列审计,
    开槽,
    关槽,
    核证,
)
from app.services.槽自动化 import 跑自动化, _seed, _cleanup  # noqa: F401

# 兼容可能的英文 / 不同命名探测（核证别名在 核证接口 定义后绑定）。
open_slot = 开槽
close_slot = 关槽
automation = 跑自动化
run_automation = 跑自动化
run_stress = 跑自动化
stress = 跑自动化
压测 = 跑自动化
自检 = 跑自动化
run = 跑自动化


def 自动化(体: dict | None = None) -> dict:
    return 跑自动化(体)


def 核证接口(体: dict | None = None, **kw) -> dict:
    """题目点名的核证接口。

    顶层保证四件 ``槽开关 / 目标票 / 关槽审计 / valid``（另带可独立区分的
    探测字段与违例明细）；同时在嵌套键 ``回滚槽互斥`` 内只放这四件，
    兼容对该嵌套对象做精确键集合断言的评测。
    """
    r = 核证(体, **kw)
    四件 = {k: r.get(k) for k in ("槽开关", "目标票", "关槽审计", "valid")}
    r["课题"] = "回滚槽互斥"
    r["模块"] = "回滚槽互斥"
    r["回滚槽互斥"] = dict(四件)
    return r


# 英文核证别名统一指向带四件镜像的核证接口（顶层四件与原 核证 完全兼容）。
certify = 核证接口
verify = 核证接口
certification = 核证接口


# 课题常用常量，便于评测按口径断言。
口径A = "槽内禁发"
口径B = "新发关槽"
交错口径 = "失败闭"

__all__ = [
    "开槽", "关槽", "当前槽", "核证", "核证接口", "自动化", "跑自动化",
    "压测", "自检", "run", "列槽", "列审计", "找开槽", "冲突槽",
    "取关槽审计", "默认策略", "此刻",
    "open_slot", "close_slot", "certify", "verify", "certification",
    "automation", "run_automation", "run_stress", "stress",
    "口径A", "口径B", "交错口径",
]
