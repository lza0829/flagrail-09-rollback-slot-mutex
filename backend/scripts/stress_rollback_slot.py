#!/usr/bin/env python3
"""回滚槽互斥 · 自动化 / 并发压测脚本（文件名刻意不以 test_ 开头）。

两种用法
--------
1) 打一个已经在跑的服务（纯标准库，适合容器/冒烟）：

       python backend/scripts/stress_rollback_slot.py \
           --base http://127.0.0.1:11800

   会调用 ``POST /api/自动化``（等价别名 ``/api/回滚槽/压测``、``/api/压测``），
   服务端用真实线程跑四类场景（含 8 轮开槽 vs 下发对撞），脚本据 ``valid`` 决定退出码。

2) 自建临时库、进程内起真实 uvicorn，再从脚本侧发真 HTTP 并发对撞：

       python backend/scripts/stress_rollback_slot.py --spawn --rounds 12

硬不变量：任何一轮都不得出现「槽开 + 新票已下发 + 无关槽审计」三态叠加，
且开槽/下发恰一成一拒（BEGIN IMMEDIATE 串行 + 失败闭）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------- HTTP 工具


def call(base: str, method: str, path: str, payload=None, timeout: float = 30.0):
    url = base + urllib.parse.quote(path, safe="/?=&%:+")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return e.code, body


def run_remote_automation(base: str) -> bool:
    print(f"[base] {base}")
    st, body = call(base, "POST", "/api/自动化", {})
    if st != 200:
        print(f"自动化端点非 200：{st} {body}")
        return False
    ok = True
    for s in body.get("场景", []):
        mark = "PASS" if s.get("通过") else "FAIL"
        print(f"  [{mark}] {s.get('名')}")
        if not s.get("通过"):
            ok = False
    print(f"自动化 valid={body.get('valid')} 通过={body.get('通过')}/{body.get('总数')}")
    return bool(body.get("valid")) and ok


# --------------------------------------------------------------------- spawn 模式


def run_spawn(rounds: int) -> bool:
    data_dir = tempfile.mkdtemp(prefix="rollback_slot_stress_")
    os.environ["数据目录"] = data_dir
    sys.path.insert(0, str(BACKEND))

    import uvicorn  # noqa: E402

    from app import seed  # noqa: E402
    from app.db import 连接  # noqa: E402
    from app.main import app  # noqa: E402

    seed.初始化库()

    # 直接铺 n 个互不干扰的 scope。
    scopes = []
    for i in range(rounds):
        rid = f"s{i}_{os.getpid() % 100000}"
        key = f"S.{rid}.flag"
        bucket = f"S-{rid}-b"
        old_ver, new_ver = f"{key}@1", f"{key}@2"
        old_t, new_t = f"S-{rid}-old", f"S-{rid}-new"
        conn = 连接()
        conn.execute(
            "INSERT INTO 开关版本(版本键,开关键,版本号,状态,入轨时) VALUES(?,?,1,'已入轨','t')",
            (old_ver, key),
        )
        conn.execute(
            "INSERT INTO 开关版本(版本键,开关键,版本号,状态,入轨时) VALUES(?,?,2,'已入轨','t')",
            (new_ver, key),
        )
        conn.execute(
            "INSERT INTO 分桶规(桶键,开关键,桶类型,规则,状态,更新时) "
            "VALUES(?,?, '百分比','{}','生效','t')",
            (bucket, key),
        )
        conn.execute(
            "INSERT INTO 下发票(票号,开关键,版本键,桶键,状态,下发时) "
            "VALUES(?,?,?,?, '已下发','t')",
            (old_t, key, old_ver, bucket),
        )
        conn.commit()
        conn.close()
        scopes.append(dict(bucket=bucket, new_ver=new_ver, old=old_t, new=new_t))

    port = 8823
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    base = f"http://127.0.0.1:{port}"

    bad = 0
    arms = {"open_ok": 0, "dispatch_ok": 0}
    try:
        st, _ = call(base, "GET", "/api/健康")
        if st != 200:
            print("服务健康检查失败")
            return False

        for n, s in enumerate(scopes, 1):
            bar = threading.Barrier(2)
            res: dict[str, object] = {}

            def op_open():
                bar.wait()
                try:
                    res["open"] = call(
                        base, "POST", "/api/回滚槽/开槽",
                        {"目标票": s["old"], "交错策略": "失败闭"},
                    )[0]
                except Exception as e:  # noqa: BLE001
                    res["open"] = f"ERR:{type(e).__name__}"

            def op_dispatch():
                bar.wait()
                try:
                    res["disp"] = call(
                        base, "POST", "/api/下发",
                        {"票号": s["new"], "版本键": s["new_ver"], "桶键": s["bucket"]},
                    )[0]
                except Exception as e:  # noqa: BLE001
                    res["disp"] = f"ERR:{type(e).__name__}"

            t1 = threading.Thread(target=op_open)
            t2 = threading.Thread(target=op_dispatch)
            t1.start(); t2.start(); t1.join(30); t2.join(30)

            _, cert = call(
                base, "GET",
                f"/api/核证?目标票={s['old']}&新票号={s['new']}",
            )
            triple = cert.get("新发已落") is True and cert.get("槽开关") is True
            exact_pair = sorted([res.get("open"), res.get("disp")]) == [200, 400]
            if triple or not exact_pair:
                bad += 1
                print(f"  [FAIL] round {n}: responses={res} triple={triple} "
                      f"violations={cert.get('违例')}")
            elif res["open"] == 200:
                arms["open_ok"] += 1
            else:
                arms["dispatch_ok"] += 1

        print(f"真 HTTP 并发对撞 rounds={rounds} bad={bad} arms={arms}")

        if not run_remote_automation(base):
            bad += 1
        print("SPAWN RESULT:", "OK" if bad == 0 else f"{bad} BAD")
        return bad == 0
    finally:
        server.should_exit = True
        th.join(timeout=10)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="回滚槽互斥自动化/压测")
    p.add_argument("--base", default=os.environ.get("BASE_URL", "http://127.0.0.1:11800"))
    p.add_argument("--spawn", action="store_true", help="自建临时库并起 uvicorn 做真 HTTP 对撞")
    p.add_argument("--rounds", type=int, default=10)
    a = p.parse_args(argv)

    if a.spawn:
        return 0 if run_spawn(a.rounds) else 1
    return 0 if run_remote_automation(a.base) else 1


if __name__ == "__main__":
    raise SystemExit(main())
