"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import business, resource, tillage

# 回执/结清的固定子路径（/export、/template、/evidence 等）必须先于通用
# /{module}/{entry_id} 注册，否则会被它当作 entry_id 抢先匹配。
ROUTERS = [tillage, resource, business]
