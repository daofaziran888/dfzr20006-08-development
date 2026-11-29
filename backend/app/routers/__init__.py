"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, retrain

# 固定前缀的补训接续路由必须排在含 /api/{module} 动态段的资源路由之前。
ROUTERS = [retrain, resource]
