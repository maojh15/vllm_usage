"""
vLLM token usage tracking middleware.

Goals:
1. Require valid API keys for model-serving endpoints.
2. Attribute every request to a user from api_keys.json.
3. Persist prompt/completion/total/cached/computed token usage.
4. Support both non-streaming and streaming OpenAI-compatible responses.
"""

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "data/token_usage/token_usage.db"


@dataclass(frozen=True)
class TrackerSettings:
    db_path: str = DEFAULT_DB_PATH
    api_keys_file: str = "api_keys.json"
    require_api_key: bool = True
    request_preview_chars: int = 200
    public_paths: frozenset[str] = field(
        default_factory=lambda: frozenset(
            {
                "/openapi.json",
                "/docs",
                "/docs/oauth2-redirect",
                "/redoc",
                "/health",
                "/ping",
                "/version",
                "/metrics",
                "/load",
            }
        )
    )
    tracked_paths: frozenset[str] = field(
        default_factory=lambda: frozenset(
            {
                "/v1/chat/completions",
                "/v1/completions",
                "/v1/responses",
                "/invocations",
                "/inference/v1/generate",
            }
        )
    )

    @classmethod
    def from_env(cls) -> "TrackerSettings":
        require_api_key = (
            os.getenv("VLLM_TOKEN_TRACKER_REQUIRE_API_KEY", "true").strip().lower()
            not in {"0", "false", "no"}
        )
        preview_chars = int(
            os.getenv("VLLM_TOKEN_TRACKER_REQUEST_PREVIEW_CHARS", "200").strip()
        )

        raw_public_paths = os.getenv("VLLM_TOKEN_TRACKER_PUBLIC_PATHS", "").strip()
        if raw_public_paths:
            public_paths = frozenset(
                part.strip() for part in raw_public_paths.split(",") if part.strip()
            )
        else:
            public_paths = cls().public_paths

        return cls(
            db_path=os.getenv("VLLM_TOKEN_TRACKER_DB_PATH", DEFAULT_DB_PATH),
            api_keys_file=os.getenv("VLLM_TOKEN_TRACKER_API_KEYS_FILE", "api_keys.json"),
            require_api_key=require_api_key,
            request_preview_chars=preview_chars,
            public_paths=public_paths,
        )


class TokenUsageDB:
    """SQLite-backed usage store."""

    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self._initialize()

    def _get_connection(self) -> sqlite3.Connection:
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(self.db_path, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA foreign_keys=ON")
            self._local.connection = connection
        return connection

    def _initialize(self) -> None:
        with self._init_lock:
            conn = self._get_connection()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    api_key TEXT UNIQUE,
                    display_name TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS token_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    model TEXT,
                    endpoint TEXT,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    computed_tokens INTEGER NOT NULL DEFAULT 0,
                    prompt_preview TEXT,
                    response_preview TEXT,
                    latency_ms REAL,
                    status_code INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(user_id)
                );

                CREATE INDEX IF NOT EXISTS idx_usage_user_created_at
                ON token_usage(user_id, created_at);

                CREATE INDEX IF NOT EXISTS idx_usage_created_at
                ON token_usage(created_at);

                CREATE INDEX IF NOT EXISTS idx_usage_request_id
                ON token_usage(request_id);
                """
            )
            conn.commit()

    def get_or_create_user(
        self,
        user_id: str,
        api_key: Optional[str],
        display_name: Optional[str],
    ) -> None:
        conn = self._get_connection()
        conn.execute(
            """
            INSERT INTO users (user_id, api_key, display_name)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                api_key=excluded.api_key,
                display_name=excluded.display_name,
                updated_at=CURRENT_TIMESTAMP
            """,
            (user_id, api_key, display_name or user_id),
        )
        conn.commit()

    def record_usage(
        self,
        *,
        user_id: str,
        request_id: str,
        model: Optional[str],
        endpoint: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        cached_tokens: int,
        prompt_preview: Optional[str],
        response_preview: Optional[str],
        latency_ms: Optional[float],
        status_code: int,
    ) -> None:
        computed_tokens = max(prompt_tokens - cached_tokens, 0)
        conn = self._get_connection()
        conn.execute(
            """
            INSERT INTO token_usage (
                user_id,
                request_id,
                model,
                endpoint,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                cached_tokens,
                computed_tokens,
                prompt_preview,
                response_preview,
                latency_ms,
                status_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                request_id,
                model,
                endpoint,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                cached_tokens,
                computed_tokens,
                prompt_preview,
                response_preview,
                latency_ms,
                status_code,
            ),
        )
        conn.commit()

    def _resolve_time_window(
        self,
        *,
        days: int = 7,
        range_name: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> tuple[datetime, datetime]:
        now = datetime.now()
        if start_time and end_time:
            start = datetime.fromisoformat(start_time)
            end = datetime.fromisoformat(end_time)
            return start, end

        if range_name == "today":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end = now
        elif range_name == "yesterday":
            end = now.replace(hour=0, minute=0, second=0, microsecond=0)
            start = end - timedelta(days=1)
        elif range_name == "last24h":
            start = now - timedelta(hours=24)
            end = now
        elif range_name == "7d":
            start = now - timedelta(days=7)
            end = now
        elif range_name == "30d":
            start = now - timedelta(days=30)
            end = now
        elif range_name == "90d":
            start = now - timedelta(days=90)
            end = now
        else:
            start = now - timedelta(days=days)
            end = now
        return start, end

    def get_user_usage_stats(
        self,
        user_id: str,
        days: int = 7,
        *,
        range_name: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> dict[str, Any]:
        conn = self._get_connection()
        start, end = self._resolve_time_window(
            days=days,
            range_name=range_name,
            start_time=start_time,
            end_time=end_time,
        )
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS request_count,
                COALESCE(SUM(prompt_tokens), 0) AS total_prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS total_completion_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(cached_tokens), 0) AS total_cached_tokens,
                COALESCE(SUM(computed_tokens), 0) AS total_computed_tokens,
                COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
            FROM token_usage
            WHERE user_id = ? AND created_at >= ? AND created_at < ?
            """,
            (
                user_id,
                start.strftime("%Y-%m-%d %H:%M:%S"),
                end.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        ).fetchone()

        return {
            "user_id": user_id,
            "period_days": days,
            "request_count": row["request_count"],
            "total_prompt_tokens": row["total_prompt_tokens"],
            "total_completion_tokens": row["total_completion_tokens"],
            "total_tokens": row["total_tokens"],
            "total_cached_tokens": row["total_cached_tokens"],
            "total_computed_tokens": row["total_computed_tokens"],
            "cache_hit_rate": round(
                row["total_cached_tokens"] / row["total_prompt_tokens"] * 100, 2
            )
            if row["total_prompt_tokens"] > 0
            else 0,
            "avg_latency_ms": round(row["avg_latency_ms"], 2),
        }

    def get_all_users_stats(
        self,
        days: int = 7,
        *,
        range_name: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        conn = self._get_connection()
        start, end = self._resolve_time_window(
            days=days,
            range_name=range_name,
            start_time=start_time,
            end_time=end_time,
        )
        rows = conn.execute(
            """
            SELECT
                user_id,
                COUNT(*) AS request_count,
                COALESCE(SUM(prompt_tokens), 0) AS total_prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS total_completion_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(cached_tokens), 0) AS total_cached_tokens,
                COALESCE(SUM(computed_tokens), 0) AS total_computed_tokens
            FROM token_usage
            WHERE created_at >= ? AND created_at < ?
            GROUP BY user_id
            ORDER BY total_tokens DESC
            """,
            (
                start.strftime("%Y-%m-%d %H:%M:%S"),
                end.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["cache_hit_rate"] = round(
                item["total_cached_tokens"] / item["total_prompt_tokens"] * 100, 2
            ) if item["total_prompt_tokens"] > 0 else 0
            results.append(item)
        return results

    def get_usage_timeseries(
        self,
        *,
        days: int = 7,
        bucket: str = "day",
        user_id: Optional[str] = None,
        range_name: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        conn = self._get_connection()
        start_time_dt, end_time_dt = self._resolve_time_window(
            days=days,
            range_name=range_name,
            start_time=start_time,
            end_time=end_time,
        )

        if bucket == "hour":
            sqlite_bucket_expr = "strftime('%Y-%m-%d %H:00:00', created_at, 'localtime')"
            step = timedelta(hours=1)
            fmt = "%Y-%m-%d %H:00:00"
            cursor_start = start_time_dt.replace(minute=0, second=0, microsecond=0)
        else:
            sqlite_bucket_expr = "strftime('%Y-%m-%d 00:00:00', created_at, 'localtime')"
            step = timedelta(days=1)
            fmt = "%Y-%m-%d 00:00:00"
            cursor_start = start_time_dt.replace(hour=0, minute=0, second=0, microsecond=0)

        sql = f"""
            SELECT
                {sqlite_bucket_expr} AS bucket,
                COUNT(*) AS request_count,
                COALESCE(SUM(prompt_tokens), 0) AS total_prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS total_completion_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(cached_tokens), 0) AS total_cached_tokens,
                COALESCE(SUM(computed_tokens), 0) AS total_computed_tokens
            FROM token_usage
            WHERE created_at >= ? AND created_at < ?
        """
        params: list[Any] = [
            start_time_dt.strftime("%Y-%m-%d %H:%M:%S"),
            end_time_dt.strftime("%Y-%m-%d %H:%M:%S"),
        ]
        if user_id:
            sql += " AND user_id = ?"
            params.append(user_id)
        sql += f" GROUP BY {sqlite_bucket_expr} ORDER BY bucket ASC"

        rows = conn.execute(sql, params).fetchall()
        row_map = {row["bucket"]: dict(row) for row in rows}

        series: list[dict[str, Any]] = []
        cursor = cursor_start
        while cursor <= end_time_dt:
            bucket_key = cursor.strftime(fmt)
            item = row_map.get(bucket_key)
            if item is None:
                item = {
                    "bucket": bucket_key,
                    "request_count": 0,
                    "total_prompt_tokens": 0,
                    "total_completion_tokens": 0,
                    "total_tokens": 0,
                    "total_cached_tokens": 0,
                    "total_computed_tokens": 0,
                }
            else:
                item["cache_hit_rate"] = round(
                    item["total_cached_tokens"] / item["total_prompt_tokens"] * 100, 2
                ) if item["total_prompt_tokens"] > 0 else 0
            if "cache_hit_rate" not in item:
                item["cache_hit_rate"] = 0
            series.append(item)
            cursor += step

        return series

    def get_usage_records(
        self,
        user_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        *,
        days: int = 7,
        range_name: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        conn = self._get_connection()
        start, end = self._resolve_time_window(
            days=days,
            range_name=range_name,
            start_time=start_time,
            end_time=end_time,
        )
        if user_id:
            rows = conn.execute(
                """
                SELECT * FROM token_usage
                WHERE user_id = ? AND created_at >= ? AND created_at < ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (
                    user_id,
                    start.strftime("%Y-%m-%d %H:%M:%S"),
                    end.strftime("%Y-%m-%d %H:%M:%S"),
                    limit,
                    offset,
                ),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM token_usage
                WHERE created_at >= ? AND created_at < ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (
                    start.strftime("%Y-%m-%d %H:%M:%S"),
                    end.strftime("%Y-%m-%d %H:%M:%S"),
                    limit,
                    offset,
                ),
            ).fetchall()
        return [dict(row) for row in rows]


class APIKeyManager:
    """Cached API key store with optional on-disk reload."""

    def __init__(self, api_keys_file: str):
        self.api_keys_file = str(api_keys_file)
        self._lock = threading.Lock()
        self._key_to_user: dict[str, dict[str, str]] = {}
        self._mtime_ns: Optional[int] = None
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        path = Path(self.api_keys_file)
        with self._lock:
            if not path.exists():
                if force:
                    self._key_to_user = {}
                    self._mtime_ns = None
                    logger.warning("API key file not found: %s", path)
                return

            stat = path.stat()
            if not force and self._mtime_ns == stat.st_mtime_ns:
                return

            with path.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)

            parsed: dict[str, dict[str, str]] = {}
            for key, info in raw.items():
                if not isinstance(info, dict):
                    continue
                user_id = str(info.get("user_id", "")).strip()
                if not user_id:
                    continue
                parsed[str(key)] = {
                    "user_id": user_id,
                    "display_name": str(info.get("display_name", user_id)),
                }

            self._key_to_user = parsed
            self._mtime_ns = stat.st_mtime_ns
            logger.info("Loaded %s API keys from %s", len(parsed), path)

    def is_valid_api_key(self, api_key: str) -> bool:
        self.reload()
        return bool(api_key) and api_key in self._key_to_user

    def get_user(self, api_key: str) -> Optional[dict[str, str]]:
        self.reload()
        return self._key_to_user.get(api_key)


class TokenUsageTracker:
    """Main tracker service."""

    def __init__(
        self,
        db: TokenUsageDB,
        api_keys: APIKeyManager,
        settings: TrackerSettings,
    ):
        self.db = db
        self.api_keys = api_keys
        self.settings = settings

    def extract_api_key(self, request: Request) -> str:
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip()

        api_key = request.headers.get("x-api-key", "").strip()
        if api_key:
            return api_key

        return request.query_params.get("api_key", "").strip()

    def should_require_api_key(self, request: Request) -> bool:
        if not self.settings.require_api_key:
            return False
        if request.method == "OPTIONS":
            return False
        return request.url.path not in self.settings.public_paths

    def should_track_usage(self, request: Request) -> bool:
        return request.url.path in self.settings.tracked_paths

    def build_auth_error_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={
                "error": {
                    "message": "Invalid or missing API key.",
                    "type": "invalid_request_error",
                    "code": "invalid_api_key",
                }
            },
        )

    def resolve_user(self, api_key: str) -> dict[str, str]:
        user = self.api_keys.get_user(api_key)
        if user is None:
            raise ValueError("API key has not been validated.")
        return user

    def ensure_user(self, api_key: str) -> dict[str, str]:
        user = self.resolve_user(api_key)
        self.db.get_or_create_user(
            user_id=user["user_id"],
            api_key=api_key,
            display_name=user["display_name"],
        )
        return user

    def extract_request_info(self, request: Request) -> dict[str, Optional[str]]:
        info: dict[str, Optional[str]] = {
            "model": None,
            "endpoint": request.url.path,
            "prompt_preview": None,
        }

        body = getattr(request, "_body_cache", None)
        if not body:
            return info

        try:
            payload = json.loads(body)
        except (TypeError, json.JSONDecodeError):
            return info

        if isinstance(payload, dict):
            model = payload.get("model")
            if isinstance(model, str):
                info["model"] = model

            messages = payload.get("messages")
            if isinstance(messages, list) and messages:
                preview = self._extract_messages_preview(messages)
                if preview:
                    info["prompt_preview"] = preview

            if info["prompt_preview"] is None:
                prompt = payload.get("prompt")
                if prompt is not None:
                    info["prompt_preview"] = str(prompt)[: self.settings.request_preview_chars]

        return info

    def _extract_messages_preview(self, messages: list[Any]) -> Optional[str]:
        user_parts: list[str] = []
        fallback_parts: list[str] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "").strip().lower()
            content = message.get("content")
            current_parts: list[str] = []
            if isinstance(content, str):
                current_parts.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        current_parts.append(item["text"])
            if not current_parts:
                continue
            if role == "user":
                user_parts = current_parts
            elif not fallback_parts:
                fallback_parts = current_parts
        parts = user_parts or fallback_parts
        if not parts:
            return None
        return "\n".join(parts)[: self.settings.request_preview_chars]

    def extract_usage_from_response(
        self,
        response_text: str,
        is_streaming: bool,
    ) -> dict[str, int]:
        usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
        }

        if not response_text:
            return usage

        try:
            if is_streaming:
                for line in response_text.splitlines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:]
                    if payload == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    usage_data = chunk.get("usage") or {}
                    if usage_data:
                        usage = self._normalize_usage_dict(usage_data)
            else:
                payload = json.loads(response_text)
                usage_data = payload.get("usage") or {}
                if usage_data:
                    usage = self._normalize_usage_dict(usage_data)
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            logger.debug("Failed to parse usage: %s", exc)

        return usage

    def _normalize_usage_dict(self, usage_data: dict[str, Any]) -> dict[str, int]:
        details = usage_data.get("prompt_tokens_details") or {}
        cached_tokens = details.get("cached_tokens", 0) or 0
        prompt_tokens = int(usage_data.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage_data.get("completion_tokens", 0) or 0)
        total_tokens = int(
            usage_data.get("total_tokens", prompt_tokens + completion_tokens) or 0
        )
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cached_tokens": int(cached_tokens),
        }

    def record_usage(
        self,
        *,
        user_id: str,
        request_info: dict[str, Optional[str]],
        response_text: str,
        is_streaming: bool,
        latency_ms: float,
        status_code: int,
    ) -> None:
        usage = self.extract_usage_from_response(response_text, is_streaming)
        if usage["total_tokens"] <= 0:
            return

        request_id = f"{request_info.get('model') or 'unknown'}_{time.time_ns()}"
        response_preview = self._build_response_preview(response_text, is_streaming)
        self.db.record_usage(
            user_id=user_id,
            request_id=request_id,
            model=request_info.get("model"),
            endpoint=request_info.get("endpoint") or "",
            prompt_tokens=usage["prompt_tokens"],
            completion_tokens=usage["completion_tokens"],
            total_tokens=usage["total_tokens"],
            cached_tokens=usage["cached_tokens"],
            prompt_preview=request_info.get("prompt_preview"),
            response_preview=response_preview,
            latency_ms=latency_ms,
            status_code=status_code,
        )

        logger.info(
            "Token Usage | User=%s | Prompt=%s (cached=%s) | Completion=%s | Total=%s | Latency=%.0fms",
            user_id,
            usage["prompt_tokens"],
            usage["cached_tokens"],
            usage["completion_tokens"],
            usage["total_tokens"],
            latency_ms,
        )

    def _build_response_preview(self, response_text: str, is_streaming: bool) -> Optional[str]:
        if not response_text:
            return None
        if not is_streaming:
            return response_text[: self.settings.request_preview_chars]

        collected: list[str] = []
        for line in response_text.splitlines():
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                continue
            try:
                chunk = json.loads(payload)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if choices:
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if isinstance(content, str) and content:
                    collected.append(content)
            if sum(len(part) for part in collected) >= self.settings.request_preview_chars:
                break
        if not collected:
            return None
        return "".join(collected)[: self.settings.request_preview_chars]


_settings_instance: Optional[TrackerSettings] = None
_db_instance: Optional[TokenUsageDB] = None
_api_keys_instance: Optional[APIKeyManager] = None
_service_instance: Optional[TokenUsageTracker] = None
_singletons_lock = threading.Lock()


def get_settings() -> TrackerSettings:
    global _settings_instance
    if _settings_instance is None:
        with _singletons_lock:
            if _settings_instance is None:
                _settings_instance = TrackerSettings.from_env()
    return _settings_instance


def get_db(db_path: Optional[str] = None) -> TokenUsageDB:
    global _db_instance
    if db_path is not None:
        return TokenUsageDB(db_path)

    if _db_instance is None:
        with _singletons_lock:
            if _db_instance is None:
                _db_instance = TokenUsageDB(get_settings().db_path)
    return _db_instance


def get_api_key_manager(api_keys_file: Optional[str] = None) -> APIKeyManager:
    global _api_keys_instance
    if api_keys_file is not None:
        return APIKeyManager(api_keys_file)

    if _api_keys_instance is None:
        with _singletons_lock:
            if _api_keys_instance is None:
                _api_keys_instance = APIKeyManager(get_settings().api_keys_file)
    return _api_keys_instance


def get_tracker_service() -> TokenUsageTracker:
    global _service_instance
    if _service_instance is None:
        with _singletons_lock:
            if _service_instance is None:
                settings = get_settings()
                _service_instance = TokenUsageTracker(
                    db=get_db(settings.db_path),
                    api_keys=get_api_key_manager(settings.api_keys_file),
                    settings=settings,
                )
    return _service_instance


async def _read_response_body(response: Response) -> bytes:
    if hasattr(response, "body") and response.body is not None:
        return response.body

    body_iterator = getattr(response, "body_iterator", None)
    if body_iterator is None:
        return b""

    chunks: list[bytes] = []
    async for chunk in body_iterator:
        if not isinstance(chunk, (bytes, memoryview)):
            chunk = str(chunk).encode("utf-8")
        chunks.append(bytes(chunk))
    return b"".join(chunks)


def _resolve_media_type(response: Response) -> Optional[str]:
    media_type = getattr(response, "media_type", None)
    if media_type is not None:
        return media_type
    return response.headers.get("content-type")


def _rebuild_response(response: Response, body: bytes) -> Response:
    headers = dict(response.headers)
    headers.pop("content-length", None)
    return Response(
        content=body,
        status_code=response.status_code,
        headers=headers,
        media_type=_resolve_media_type(response),
        background=response.background,
    )


def _wrap_streaming_response(
    *,
    response: StreamingResponse,
    tracker: TokenUsageTracker,
    user_id: str,
    request_info: dict[str, Optional[str]],
    start_time: float,
) -> StreamingResponse:
    headers = dict(response.headers)
    headers.pop("content-length", None)

    async def wrapped_iterator():
        chunks: list[bytes] = []
        try:
            async for chunk in response.body_iterator:
                if not isinstance(chunk, (bytes, memoryview)):
                    chunk = str(chunk).encode("utf-8")
                chunk_bytes = bytes(chunk)
                chunks.append(chunk_bytes)
                yield chunk_bytes
        finally:
            try:
                latency_ms = (time.time() - start_time) * 1000
                response_text = b"".join(chunks).decode("utf-8", errors="replace")
                tracker.record_usage(
                    user_id=user_id,
                    request_info=request_info,
                    response_text=response_text,
                    is_streaming=True,
                    latency_ms=latency_ms,
                    status_code=response.status_code,
                )
            except Exception as exc:
                logger.error("Failed to record streaming usage: %s", exc, exc_info=True)

    return StreamingResponse(
        content=wrapped_iterator(),
        status_code=response.status_code,
        headers=headers,
        media_type=_resolve_media_type(response),
        background=response.background,
    )


async def _cache_request_body(request: Request) -> bytes:
    """Only read request bodies for methods that commonly carry payloads."""
    if request.method.upper() not in {"POST", "PUT", "PATCH"}:
        request._body_cache = b""
        return b""

    body = await request.body()
    request._body_cache = body
    return body


async def token_tracking_middleware(request: Request, call_next):
    """FastAPI middleware entrypoint for vLLM."""
    start_time = time.time()
    settings = get_settings()

    if request.method == "OPTIONS":
        return await call_next(request)

    is_public_path = request.url.path in settings.public_paths
    is_tracked_path = request.url.path in settings.tracked_paths

    if is_public_path and not is_tracked_path:
        return await call_next(request)

    tracker = get_tracker_service()

    api_key = tracker.extract_api_key(request)
    if tracker.should_require_api_key(request) and not tracker.api_keys.is_valid_api_key(api_key):
        return tracker.build_auth_error_response()

    if not tracker.should_track_usage(request):
        return await call_next(request)

    await _cache_request_body(request)
    request_info = tracker.extract_request_info(request)

    user_id: Optional[str] = None
    if api_key:
        user = tracker.ensure_user(api_key)
        user_id = user["user_id"]

    response = await call_next(request)
    is_streaming = "text/event-stream" in str(response.headers.get("content-type", ""))

    if is_streaming and user_id and hasattr(response, "body_iterator"):
        return _wrap_streaming_response(
            response=response,
            tracker=tracker,
            user_id=user_id,
            request_info=request_info,
            start_time=start_time,
        )

    body = await _read_response_body(response)
    if user_id:
        try:
            tracker.record_usage(
                user_id=user_id,
                request_info=request_info,
                response_text=body.decode("utf-8", errors="replace"),
                is_streaming=False,
                latency_ms=(time.time() - start_time) * 1000,
                status_code=response.status_code,
            )
        except Exception as exc:
            logger.error("Failed to record usage: %s", exc, exc_info=True)

    return _rebuild_response(response, body)


def create_token_tracking_middleware():
    return token_tracking_middleware


def print_usage_report(db: Optional[TokenUsageDB] = None, days: int = 7) -> None:
    active_db = db or get_db()
    stats_list = active_db.get_all_users_stats(days)

    print("\n" + "=" * 78)
    print(f"Token usage report (last {days} days)")
    print("=" * 78)

    if not stats_list:
        print("No usage data.")
        return

    print(
        f"{'User':<20} {'Reqs':>6} {'Prompt':>12} {'Completion':>12} "
        f"{'Cached':>12} {'Rate':>8} {'Total':>12}"
    )
    print("-" * 78)

    for stats in stats_list:
        print(
            f"{stats['user_id']:<20} "
            f"{stats['request_count']:>6} "
            f"{stats['total_prompt_tokens']:>12,} "
            f"{stats['total_completion_tokens']:>12,} "
            f"{stats['total_cached_tokens']:>12,} "
            f"{stats['cache_hit_rate']:>7.1f}% "
            f"{stats['total_tokens']:>12,}"
        )
