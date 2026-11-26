"""仓库级 pytest 引导（兼容评测从仓库根或 backend/ 目录运行）。

底座应用包位于 ``backend/app``。从仓库根直接跑 pytest 且评测用例
``import app...`` 时，这里把 ``backend`` 加入 sys.path；若评测从
``backend/`` 内运行，pytest 自身的 rootdir 插入已能找到 app，本文件不产生副作用。
数据目录等仍由评测用例/夹具通过 ``数据目录`` 环境变量自行指定，这里不预设。
"""

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent / "backend"
if _BACKEND.is_dir() and str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
