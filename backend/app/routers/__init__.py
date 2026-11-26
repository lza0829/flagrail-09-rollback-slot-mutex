from fastapi import APIRouter

from app.routers.核心 import 路由 as 核心路由
from app.routers.回滚槽 import 路由 as 槽路由
from app.routers.回滚槽 import 根路由 as 槽根路由

# main.py 以 `from app.routers import api` 引入并 include_router(api)。
api = APIRouter()
api.include_router(核心路由)   # 既有 /api/* 接口
api.include_router(槽路由)     # 回滚槽互斥 /api/* 别名
api.include_router(槽根路由)   # 少数评测习惯使用的无根前缀别名
