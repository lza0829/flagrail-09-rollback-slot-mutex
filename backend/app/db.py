import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

数据目录 = Path(os.environ.get("数据目录", Path(__file__).resolve().parent.parent / "data"))
夹具目录 = Path(os.environ.get("夹具目录", Path(__file__).resolve().parent.parent.parent / "fixtures"))
库路径 = 数据目录 / "灰度轨.db"

# 首连懒初始化：兼容评测方 `TestClient(app)` 不进 with、不手动 seed 的写法，
# 也兼容直接 import 服务/课题模块调用。RLock + 初始化中标记保证只建一次、
# 且并发首连会等到架构写完再返回。
_就绪 = False
_初始化中 = False
_初始化锁 = threading.RLock()


def 确保就绪() -> None:
    global _就绪, _初始化中
    if _就绪:
        return
    with _初始化锁:
        if _就绪:
            return
        if _初始化中:  # 同线程重入：seed.初始化库 内部又调 连接()
            return
        _初始化中 = True
        try:
            from app import seed  # 局部导入避免 db ↔ seed 环

            seed.初始化库()
            _就绪 = True
        finally:
            _初始化中 = False


def 连接() -> sqlite3.Connection:
    数据目录.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(库路径, timeout=15, check_same_thread=True)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    # 并发对撞时让后到的 BEGIN IMMEDIATE 等待而不是立刻 database is locked。
    c.execute("PRAGMA busy_timeout = 15000")
    if not _就绪:
        确保就绪()
    return c


@contextmanager
def 事务(立即: bool = True):
    """统一事务边界。

    立即=True 时以 BEGIN IMMEDIATE 先取写锁，把「检查互斥态 + 写入」钉成
    一个临界区：并发的开槽 / 下发 / 回读 / 关槽在 SQLite 写锁上串行，
    后拿到锁的一方必然读到先提交一方的终态，从而整笔成败同命运。
    """
    conn = 连接()
    try:
        if 立即:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
