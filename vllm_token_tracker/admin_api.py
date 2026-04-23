"""
Admin API for token usage reporting.
"""

import argparse
import csv
import io
import sys
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from .middleware import DEFAULT_DB_PATH, TokenUsageDB, get_db, print_usage_report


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


class TimeseriesPoint(BaseModel):
    bucket: str
    request_count: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cached_tokens: int
    total_computed_tokens: int
    cache_hit_rate: float


STATIC_DIR = Path(__file__).resolve().parent / "static"
DASHBOARD_HTML = STATIC_DIR / "admin_dashboard.html"


def build_time_filters(
    range_name: Optional[str],
    start_time: Optional[str],
    end_time: Optional[str],
) -> dict[str, Optional[str]]:
    return {
        "range_name": range_name,
        "start_time": start_time,
        "end_time": end_time,
    }


def create_admin_app(db_path: str = DEFAULT_DB_PATH) -> FastAPI:
    app = FastAPI(
        title="vLLM Token Usage Admin API",
        description="Query token usage grouped by API-key user.",
        version="2.0.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    db: TokenUsageDB = get_db(db_path)

    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse(url="/dashboard")

    @app.get("/dashboard", include_in_schema=False)
    async def dashboard():
        return FileResponse(DASHBOARD_HTML)

    @app.get("/api/health")
    async def health_check():
        return {"status": "ok", "db_path": db_path}

    @app.get("/api/stats/overview")
    async def get_overview(
        days: int = Query(7, ge=1, le=365),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        stats = db.get_all_users_stats(
            days,
            **build_time_filters(range_name, start_time, end_time),
        )
        return {
            "period_days": days,
            "range": range_name,
            "start_time": start_time,
            "end_time": end_time,
            "user_count": len(stats),
            "users": [AllUsersStats(**item) for item in stats],
        }

    @app.get("/api/stats/timeseries")
    async def get_timeseries(
        days: int = Query(7, ge=1, le=365),
        bucket: str = Query("day", pattern="^(hour|day)$"),
        user_id: Optional[str] = Query(None),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        points = db.get_usage_timeseries(
            days=days,
            bucket=bucket,
            user_id=user_id,
            **build_time_filters(range_name, start_time, end_time),
        )
        return {
            "period_days": days,
            "bucket": bucket,
            "user_id": user_id,
            "range": range_name,
            "start_time": start_time,
            "end_time": end_time,
            "points": [TimeseriesPoint(**point) for point in points],
        }

    @app.get("/api/users/{user_id}/stats")
    async def get_user_stats(
        user_id: str,
        days: int = Query(7, ge=1, le=365),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        stats = db.get_user_usage_stats(
            user_id,
            days,
            **build_time_filters(range_name, start_time, end_time),
        )
        if stats["request_count"] == 0:
            raise HTTPException(status_code=404, detail="User not found or no data.")
        return UserUsageStats(**stats)

    @app.get("/api/users/{user_id}/records")
    async def get_user_records(
        user_id: str,
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
        days: int = Query(7, ge=1, le=365),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        records = db.get_usage_records(
            user_id=user_id,
            limit=limit,
            offset=offset,
            days=days,
            **build_time_filters(range_name, start_time, end_time),
        )
        return {
            "user_id": user_id,
            "total_records": len(records),
            "records": [UsageRecord(**record) for record in records],
        }

    @app.get("/api/records")
    async def get_all_records(
        user_id: Optional[str] = Query(None),
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        days: int = Query(7, ge=1, le=365),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        records = db.get_usage_records(
            user_id=user_id,
            limit=limit,
            offset=offset,
            days=days,
            **build_time_filters(range_name, start_time, end_time),
        )
        return {
            "user_id": user_id,
            "total_records": len(records),
            "records": [UsageRecord(**record) for record in records],
        }

    @app.get("/api/export.csv")
    async def export_csv(
        user_id: Optional[str] = Query(None),
        days: int = Query(7, ge=1, le=365),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        records = db.get_usage_records(
            user_id=user_id,
            limit=100000,
            offset=0,
            days=days,
            **build_time_filters(range_name, start_time, end_time),
        )
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "id",
            "created_at",
            "user_id",
            "request_id",
            "model",
            "endpoint",
            "prompt_tokens",
            "cached_tokens",
            "computed_tokens",
            "completion_tokens",
            "total_tokens",
            "latency_ms",
            "status_code",
            "prompt_preview",
            "response_preview",
        ])
        for record in records:
            writer.writerow([
                record.get("id"),
                record.get("created_at"),
                record.get("user_id"),
                record.get("request_id"),
                record.get("model"),
                record.get("endpoint"),
                record.get("prompt_tokens"),
                record.get("cached_tokens"),
                record.get("computed_tokens"),
                record.get("completion_tokens"),
                record.get("total_tokens"),
                record.get("latency_ms"),
                record.get("status_code"),
                record.get("prompt_preview"),
                record.get("response_preview"),
            ])
        filename = "usage_export.csv" if not user_id else f"usage_export_{user_id}.csv"
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/report")
    async def get_report(
        days: int = Query(7, ge=1, le=365),
        range_name: Optional[str] = Query(None, alias="range"),
        start_time: Optional[str] = Query(None),
        end_time: Optional[str] = Query(None),
    ):
        old_stdout = sys.stdout
        try:
            sys.stdout = buffer = io.StringIO()
            print_usage_report(db, days)
        finally:
            sys.stdout = old_stdout
        return {"report": buffer.getvalue()}

    return app


def main():
    parser = argparse.ArgumentParser(description="vLLM Token Usage Admin API")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    args = parser.parse_args()

    app = create_admin_app(args.db)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
