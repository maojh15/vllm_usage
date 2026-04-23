"""
Token 使用量管理 API

提供 RESTful API 查询 token 使用量统计，可独立部署或集成到 vLLM 服务中。

启动方式:
  python admin_api.py --port 8080 --db token_usage.db
"""

import argparse
import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional

from .middleware import get_db, TokenUsageDB, print_usage_report


# ==================== API 响应模型 ====================

class UserUsageStats(BaseModel):
    user_id: str
    period_days: int
    request_count: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cached_tokens: int
    total_computed_tokens: int
    cache_hit_rate: float
    avg_latency_ms: float


class UsageRecord(BaseModel):
    id: int
    user_id: str
    request_id: str
    model: Optional[str]
    endpoint: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_tokens: int
    computed_tokens: int
    prompt_preview: Optional[str]
    response_preview: Optional[str]
    latency_ms: Optional[float]
    status_code: int
    created_at: str


class AllUsersStats(BaseModel):
    user_id: str
    request_count: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cached_tokens: int
    total_computed_tokens: int
    cache_hit_rate: float


# ==================== FastAPI 应用 ====================

def create_admin_app(db_path: str = "token_usage.db") -> FastAPI:
    """创建管理 API 应用"""
    app = FastAPI(
        title="vLLM Token Usage Admin API",
        description="vLLM 服务端 Token 使用量管理与查询 API",
        version="1.0.0",
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    db: TokenUsageDB = get_db(db_path)

    # ==================== 接口 ====================

    @app.get("/api/health")
    async def health_check():
        """健康检查"""
        return {"status": "ok", "db_path": db_path}

    @app.get("/api/stats/overview")
    async def get_overview(days: int = Query(7, ge=1, le=365)):
        """
        获取所有用户的 token 使用概览
        """
        stats_list = db.get_all_users_stats(days)
        return {
            "period_days": days,
            "user_count": len(stats_list),
            "users": [AllUsersStats(**s) for s in stats_list],
        }

    @app.get("/api/users/{user_id}/stats")
    async def get_user_stats(user_id: str, days: int = Query(7, ge=1, le=365)):
        """
        获取指定用户的 token 使用统计
        
        - **user_id**: 用户 ID
        - **days**: 统计天数（默认 7 天）
        """
        stats = db.get_user_usage_stats(user_id, days)
        if not stats or stats["request_count"] == 0:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found or no data")
        return UserUsageStats(**stats)

    @app.get("/api/users/{user_id}/records")
    async def get_user_records(
        user_id: str,
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ):
        """
        获取指定用户的 token 使用明细记录
        
        - **user_id**: 用户 ID
        - **limit**: 返回条数（默认 50）
        - **offset**: 偏移量
        """
        records = db.get_usage_records(user_id, limit, offset)
        return {
            "user_id": user_id,
            "total_records": len(records),
            "records": [UsageRecord(**r) for r in records],
        }

    @app.get("/api/records")
    async def get_all_records(
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
    ):
        """
        获取所有用户的 token 使用明细记录（最近）
        """
        records = db.get_usage_records(limit=limit, offset=offset)
        return {
            "total_records": len(records),
            "records": [UsageRecord(**r) for r in records],
        }

    @app.get("/api/report")
    async def get_report(days: int = Query(7, ge=1, le=365)):
        """
        获取格式化的 token 使用报告（纯文本）
        """
        import io
        import sys
        old_stdout = sys.stdout
        sys.stdout = buffer = io.StringIO()
        print_usage_report(db, days)
        sys.stdout = old_stdout
        return {"report": buffer.getvalue()}

    return app


# ==================== CLI 入口 ====================

def main():
    parser = argparse.ArgumentParser(description="vLLM Token Usage Admin API")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to")
    parser.add_argument("--port", type=int, default=8080, help="Port to bind to")
    parser.add_argument("--db", default="token_usage.db", help="SQLite database path")
    args = parser.parse_args()

    app = create_admin_app(args.db)
    print(f"🚀 Admin API starting at http://{args.host}:{args.port}")
    print(f"📊 Database: {args.db}")
    print(f"📖 API Docs: http://{args.host}:{args.port}/docs")

    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
