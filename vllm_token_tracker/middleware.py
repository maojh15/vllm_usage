"""
vLLM 服务端 Token 使用量统计中间件

功能:
1. 统计每个用户的 token 使用量（按 API Key 识别用户）
2. 区分缓存命中 (cached_tokens) 和实际计算的 token
3. 持久化到 SQLite 数据库
4. 提供查询 API

使用方式:
  vllm serve <model> \
    --enable-prompt-tokens-details \
    --enable-prefix-caching \
    --middleware vllm_token_tracker.middleware:token_tracking_middleware
"""

import json
import time
import sqlite3
import threading
import logging
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Request, Response

logger = logging.getLogger(__name__)


# ==================== 数据库层 ====================

class TokenUsageDB:
    """SQLite 数据库，存储用户 token 使用量"""

    def __init__(self, db_path: str = "token_usage.db"):
        self.db_path = db_path
        self._local = threading.local()
        self._lock = threading.Lock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """获取线程安全的数据库连接"""
        if not hasattr(self._local, 'connection') or self._local.connection is None:
            self._local.connection = sqlite3.connect(self.db_path, check_same_thread=False)
            self._local.connection.row_factory = sqlite3.Row
            self._local.connection.execute("PRAGMA journal_mode=WAL")  # 提高并发性能
        return self._local.connection

    def _init_db(self):
        """初始化数据库表结构"""
        conn = self._get_connection()
        conn.executescript("""
            -- 用户表
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                api_key TEXT UNIQUE,
                display_name TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            -- token 使用记录表
            CREATE TABLE IF NOT EXISTS token_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                model TEXT,
                endpoint TEXT,
                
                -- token 统计
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                
                -- 缓存命中统计（核心）
                cached_tokens INTEGER DEFAULT 0,
                computed_tokens INTEGER DEFAULT 0,
                
                -- 请求详情
                prompt_preview TEXT,
                response_preview TEXT,
                latency_ms REAL,
                status_code INTEGER,
                
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            );

            -- 索引
            CREATE INDEX IF NOT EXISTS idx_usage_user ON token_usage(user_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_usage_time ON token_usage(created_at);
            CREATE INDEX IF NOT EXISTS idx_usage_request ON token_usage(request_id);

            -- 用户配额表（可选）
            CREATE TABLE IF NOT EXISTS user_quota (
                user_id TEXT PRIMARY KEY,
                max_tokens_per_day INTEGER DEFAULT 1000000,
                max_tokens_per_month INTEGER DEFAULT 10000000,
                max_requests_per_minute INTEGER DEFAULT 60,
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            );
        """)
        conn.commit()

    def get_or_create_user(self, user_id: str, api_key: str = None,
                           display_name: str = None) -> str:
        """获取或创建用户"""
        conn = self._get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT user_id FROM users WHERE user_id = ?", (user_id,)
        )
        if cursor.fetchone():
            return user_id

        cursor.execute(
            "INSERT OR IGNORE INTO users (user_id, api_key, display_name) VALUES (?, ?, ?)",
            (user_id, api_key, display_name or user_id)
        )
        conn.commit()
        return user_id

    def record_usage(self, user_id: str, request_id: str, model: str,
                     endpoint: str, prompt_tokens: int, completion_tokens: int,
                     total_tokens: int, cached_tokens: int = 0,
                     computed_tokens: int = 0, prompt_preview: str = None,
                     response_preview: str = None, latency_ms: float = None,
                     status_code: int = 200):
        """记录 token 使用量"""
        conn = self._get_connection()
        computed = computed_tokens if computed_tokens > 0 else (prompt_tokens - cached_tokens)
        conn.execute("""
            INSERT INTO token_usage (
                user_id, request_id, model, endpoint,
                prompt_tokens, completion_tokens, total_tokens,
                cached_tokens, computed_tokens,
                prompt_preview, response_preview, latency_ms, status_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, request_id, model, endpoint,
            prompt_tokens, completion_tokens, total_tokens,
            cached_tokens, computed,
            prompt_preview, response_preview, latency_ms, status_code
        ))
        conn.commit()

    def get_user_usage_stats(self, user_id: str, days: int = 7) -> dict:
        """获取用户 token 使用统计"""
        conn = self._get_connection()
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        conn.execute("""
            SELECT 
                COUNT(*) as request_count,
                COALESCE(SUM(prompt_tokens), 0) as total_prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) as total_completion_tokens,
                COALESCE(SUM(total_tokens), 0) as total_tokens,
                COALESCE(SUM(cached_tokens), 0) as total_cached_tokens,
                COALESCE(SUM(computed_tokens), 0) as total_computed_tokens,
                COALESCE(AVG(latency_ms), 0) as avg_latency_ms
            FROM token_usage
            WHERE user_id = ? AND created_at >= ?
        """, (user_id, since))

        row = conn.fetchone()
        return {
            "user_id": user_id,
            "period_days": days,
            "request_count": row["request_count"],
            "total_prompt_tokens": row["total_prompt_tokens"],
            "total_completion_tokens": row["total_completion_tokens"],
            "total_tokens": row["total_tokens"],
            "total_cached_tokens": row["total_cached_tokens"],
            "total_computed_tokens": row["total_computed_tokens"],
            "cache_hit_rate": round(row["total_cached_tokens"] / row["total_prompt_tokens"] * 100, 2)
                              if row["total_prompt_tokens"] > 0 else 0,
            "avg_latency_ms": round(row["avg_latency_ms"], 2),
        }

    def get_all_users_stats(self, days: int = 7) -> list:
        """获取所有用户的使用统计"""
        conn = self._get_connection()
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        conn.execute("""
            SELECT 
                user_id,
                COUNT(*) as request_count,
                COALESCE(SUM(prompt_tokens), 0) as total_prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) as total_completion_tokens,
                COALESCE(SUM(total_tokens), 0) as total_tokens,
                COALESCE(SUM(cached_tokens), 0) as total_cached_tokens,
                COALESCE(SUM(computed_tokens), 0) as total_computed_tokens
            FROM token_usage
            WHERE created_at >= ?
            GROUP BY user_id
            ORDER BY total_tokens DESC
        """, (since,))

        results = []
        for row in conn.fetchall():
            stats = dict(row)
            stats["cache_hit_rate"] = round(
                stats["total_cached_tokens"] / stats["total_prompt_tokens"] * 100, 2
            ) if stats["total_prompt_tokens"] > 0 else 0
            results.append(stats)
        return results

    def get_usage_records(self, user_id: str = None, limit: int = 100,
                          offset: int = 0) -> list:
        """获取使用记录明细"""
        conn = self._get_connection()
        if user_id:
            conn.execute("""
                SELECT * FROM token_usage
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            """, (user_id, limit, offset))
        else:
            conn.execute("""
                SELECT * FROM token_usage
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            """, (limit, offset))

        return [dict(row) for row in conn.fetchall()]

    def close(self):
        """关闭数据库连接"""
        if hasattr(self._local, 'connection') and self._local.connection:
            self._local.connection.close()
            self._local.connection = None


# ==================== 全局数据库实例 ====================

_db_instance: Optional[TokenUsageDB] = None
_db_lock = threading.Lock()


def get_db(db_path: str = "token_usage.db") -> TokenUsageDB:
    """获取全局数据库实例（单例）"""
    global _db_instance
    if _db_instance is None:
        with _db_lock:
            if _db_instance is None:
                _db_instance = TokenUsageDB(db_path)
    return _db_instance


# ==================== API Key 到用户的映射 ====================

class APIKeyManager:
    """管理 API Key 到用户的映射"""

    def __init__(self):
        # 默认 API Key 映射，实际应该从配置文件或数据库加载
        self._key_to_user = {
            "sk-user-001": {"user_id": "user_001", "display_name": "用户A"},
            "sk-user-002": {"user_id": "user_002", "display_name": "用户B"},
            "sk-user-003": {"user_id": "user_003", "display_name": "用户C"},
        }
        # 没有 API Key 时的默认用户
        self._default_user = "anonymous"

    def get_user_from_key(self, api_key: str) -> dict:
        """从 API Key 获取用户信息"""
        if api_key in self._key_to_user:
            return self._key_to_user[api_key]
        # 未知 key 也创建用户
        user_id = f"user_{api_key[-8:]}" if len(api_key) > 8 else f"user_{api_key}"
        return {"user_id": user_id, "display_name": user_id}

    def get_user_id(self, api_key: str) -> str:
        """从 API Key 获取用户 ID"""
        if not api_key:
            return self._default_user
        return self.get_user_from_key(api_key)["user_id"]

    def load_from_file(self, filepath: str):
        """从 JSON 文件加载 API Key 映射"""
        try:
            with open(filepath, 'r') as f:
                data = json.load(f)
                for key, info in data.items():
                    self._key_to_user[key] = info
            logger.info(f"Loaded {len(data)} API keys from {filepath}")
        except Exception as e:
            logger.warning(f"Failed to load API keys from {filepath}: {e}")


# ==================== FastAPI Middleware ====================

class TokenUsageTracker:
    """Token 使用量跟踪器 - 核心中间件逻辑"""

    def __init__(self, db: TokenUsageDB, api_key_manager: APIKeyManager):
        self.db = db
        self.api_key_manager = api_key_manager

    def extract_api_key(self, request: Request) -> str:
        """从请求中提取 API Key"""
        # 方式 1: Authorization header (Bearer token)
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:]

        # 方式 2: OpenAI 兼容的 api-key header
        api_key = request.headers.get("x-api-key", "")
        if api_key:
            return api_key

        # 方式 3: 查询参数
        api_key = request.query_params.get("api_key", "")
        if api_key:
            return api_key

        return ""

    def extract_user_id(self, request: Request) -> str:
        """从请求中提取用户 ID"""
        api_key = self.extract_api_key(request)
        user_id = self.api_key_manager.get_user_id(api_key)

        # 确保用户存在于数据库中
        user_info = self.api_key_manager.get_user_from_key(api_key) if api_key else None
        self.db.get_or_create_user(
            user_id=user_id,
            api_key=api_key or None,
            display_name=user_info["display_name"] if user_info else None
        )

        return user_id

    def extract_usage_from_response(self, response_body: str, is_streaming: bool = False) -> dict:
        """从 API 响应中提取 token 使用量"""
        usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
        }

        try:
            if is_streaming:
                # SSE 流式响应，解析最后一个包含 usage 的 chunk
                for line in response_body.split("\n"):
                    if line.startswith("data: "):
                        data_str = line[6:]
                        if data_str == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                            if "usage" in data and data["usage"]:
                                usage_data = data["usage"]
                                usage["prompt_tokens"] = usage_data.get("prompt_tokens", 0)
                                usage["completion_tokens"] = usage_data.get("completion_tokens", 0)
                                usage["total_tokens"] = usage_data.get("total_tokens", 0)
                                # 提取缓存命中信息
                                details = usage_data.get("prompt_tokens_details", {})
                                if details:
                                    usage["cached_tokens"] = details.get("cached_tokens", 0) or 0
                        except json.JSONDecodeError:
                            continue
            else:
                # 非流式响应
                data = json.loads(response_body)
                usage_data = data.get("usage", {})
                if usage_data:
                    usage["prompt_tokens"] = usage_data.get("prompt_tokens", 0)
                    usage["completion_tokens"] = usage_data.get("completion_tokens", 0)
                    usage["total_tokens"] = usage_data.get("total_tokens", 0)
                    # 提取缓存命中信息
                    details = usage_data.get("prompt_tokens_details", {})
                    if details:
                        usage["cached_tokens"] = details.get("cached_tokens", 0) or 0
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.debug(f"Failed to parse response for usage stats: {e}")

        return usage

    def extract_request_info(self, request: Request) -> dict:
        """从请求中提取信息"""
        info = {
            "model": None,
            "endpoint": request.url.path,
            "prompt_preview": None,
        }

        # 尝试从请求体中提取信息（非阻塞）
        try:
            body = getattr(request, "_body_cache", None)
            if body:
                body_data = json.loads(body)
                info["model"] = body_data.get("model")
                # 提取 prompt 预览
                messages = body_data.get("messages", [])
                prompt = body_data.get("prompt", "")
                if messages:
                    info["prompt_preview"] = str(messages[0].get("content", ""))[:200]
                elif prompt:
                    info["prompt_preview"] = str(prompt)[:200]
        except (json.JSONDecodeError, AttributeError):
            pass

        return info


# ==================== 中间件工厂函数 ====================

async def token_tracking_middleware(request: Request, call_next):
    """
    FastAPI ASGI 中间件 - 跟踪每个请求的 token 使用量
    
    挂载方式:
    1. 在 vllm serve 命令中:
       vllm serve <model> --enable-prompt-tokens-details --middleware vllm_token_tracker.middleware:token_tracking_middleware
    
    2. 或在自定义 API 服务器中:
       app.middleware("http")(token_tracking_middleware)
    """
    start_time = time.time()

    # 初始化组件
    db = get_db()
    api_key_mgr = APIKeyManager()
    tracker = TokenUsageTracker(db, api_key_mgr)

    # 提取用户信息
    user_id = tracker.extract_user_id(request)

    # 提取请求信息
    request_info = tracker.extract_request_info(request)

    # 缓存请求体供后续解析使用
    body_bytes = await request.body()
    request._body_cache = body_bytes

    # 执行请求
    response = await call_next(request)

    # 计算延迟
    latency_ms = (time.time() - start_time) * 1000

    # 解析响应体
    is_streaming = "text/event-stream" in str(response.headers.get("content-type", ""))

    try:
        # 读取响应内容
        body = b""
        if hasattr(response, "body"):
            body = response.body
        elif hasattr(response, "iter_bytes"):
            body = b"".join([chunk async for chunk in response.iter_bytes()])

        response_text = body.decode("utf-8", errors="replace") if body else ""

        # 提取 token 使用量
        usage = tracker.extract_usage_from_response(response_text, is_streaming)

        # 记录到数据库
        if usage["total_tokens"] > 0:
            db.record_usage(
                user_id=user_id,
                request_id=request_info.get("model", "unknown") + "_" + str(int(time.time())),
                model=request_info.get("model", "unknown"),
                endpoint=request_info.get("endpoint", ""),
                prompt_tokens=usage["prompt_tokens"],
                completion_tokens=usage["completion_tokens"],
                total_tokens=usage["total_tokens"],
                cached_tokens=usage["cached_tokens"],
                prompt_preview=request_info.get("prompt_preview"),
                latency_ms=latency_ms,
                status_code=response.status_code,
            )

            logger.info(
                f"Token Usage | User: {user_id} | "
                f"Prompt: {usage['prompt_tokens']} (cached: {usage['cached_tokens']}) | "
                f"Completion: {usage['completion_tokens']} | "
                f"Total: {usage['total_tokens']} | "
                f"Latency: {latency_ms:.0f}ms"
            )

    except Exception as e:
        logger.error(f"Error tracking token usage: {e}", exc_info=True)

    # 返回原始响应
    if hasattr(response, "body"):
        response.body = body if body else response.body
        return response
    else:
        # 对于流式响应，创建新的响应对象
        return Response(
            content=body,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=response.headers.get("content-type", "application/json"),
        )


def create_token_tracking_middleware():
    """
    中间件工厂函数 - 供 vLLM --middleware 参数使用
    
    vLLM 支持两种方式:
    1. 传入 ASGI 应用: --middleware module.path:middleware_function
    2. 传入工厂函数: --middleware module.path:create_middleware
    
    这个工厂函数返回中间件，方便配置。
    """
    return token_tracking_middleware


# ==================== 便捷函数 ====================

def print_usage_report(db: TokenUsageDB = None, days: int = 7):
    """打印 token 使用量报告"""
    if db is None:
        db = get_db()

    print("\n" + "=" * 70)
    print(f"📊 Token 使用量报告 (最近 {days} 天)")
    print("=" * 70)

    stats_list = db.get_all_users_stats(days)
    if not stats_list:
        print("暂无数据")
        return

    # 表头
    print(f"\n{'用户':<15} {'请求数':>8} {'输入Token':>12} {'输出Token':>12} "
          f"{'缓存命中':>10} {'命中率':>8} {'合计':>12}")
    print("-" * 85)

    for stats in stats_list:
        print(
            f"{stats['user_id']:<15} "
            f"{stats['request_count']:>8} "
            f"{stats['total_prompt_tokens']:>12,} "
            f"{stats['total_completion_tokens']:>12,} "
            f"{stats['total_cached_tokens']:>10,} "
            f"{stats['cache_hit_rate']:>7.1f}% "
            f"{stats['total_tokens']:>12,}"
        )

    # 汇总
    total_requests = sum(s["request_count"] for s in stats_list)
    total_prompt = sum(s["total_prompt_tokens"] for s in stats_list)
    total_completion = sum(s["total_completion_tokens"] for s in stats_list)
    total_cached = sum(s["total_cached_tokens"] for s in stats_list)
    total_all = sum(s["total_tokens"] for s in stats_list)
    overall_cache_rate = (total_cached / total_prompt * 100) if total_prompt > 0 else 0

    print("-" * 85)
    print(
        f"{'合计':<15} "
        f"{total_requests:>8} "
        f"{total_prompt:>12,} "
        f"{total_completion:>12,} "
        f"{total_cached:>10,} "
        f"{overall_cache_rate:>7.1f}% "
        f"{total_all:>12,}"
    )
    print("=" * 70)


if __name__ == "__main__":
    # 测试数据库功能
    db = get_db(":memory:")
    print("数据库初始化成功")
    print_usage_report(db)
