# vLLM 服务端 Token 使用量统计

**服务端**统计每个用户的 token 使用量，支持 **缓存命中（Prefix Cache Hit）** 统计，按用户维度持久化存储。

## 🎯 功能特性

- ✅ **按用户统计**：通过 API Key 识别用户，独立统计每个用户的 token 使用量
- ✅ **缓存命中统计**：区分 `cached_tokens`（命中 prefix cache）和 `computed_tokens`（实际计算）
- ✅ **持久化存储**：SQLite 数据库存储所有请求记录
- ✅ **管理 API**：RESTful API 查询统计结果，支持按用户、按时间维度查询
- ✅ **多种集成方式**：支持 vLLM middleware、自定义服务器、独立管理 API

## 📊 Token 统计字段

| 字段 | 说明 |
|------|------|
| `prompt_tokens` | 输入 prompt 的总 token 数 |
| `completion_tokens` | 生成输出的 token 数 |
| `total_tokens` | prompt_tokens + completion_tokens |
| `cached_tokens` | **命中 prefix cache 的 token 数**（无需重新计算） |
| `computed_tokens` | 实际参与计算的 token 数（= prompt_tokens - cached_tokens） |
| `cache_hit_rate` | 缓存命中率（cached_tokens / prompt_tokens × 100%） |

## 🚀 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置 API Key 映射

编辑 `api_keys.json`，配置 API Key 到用户的映射：

```json
{
    "sk-user-001": {
        "user_id": "user_001",
        "display_name": "用户A - 研发团队"
    },
    "sk-user-002": {
        "user_id": "user_002",
        "display_name": "用户B - 数据分析"
    }
}
```

### 3. 启动 vLLM 服务（带 token 统计）

**方式 1：使用启动脚本（推荐）**

```bash
# Linux/Mac
chmod +x start_vllm.sh
./start_vllm.sh

# Windows PowerShell
.\start_vllm.ps1
```

**方式 2：直接命令行启动**

```bash
# 确保当前目录在 PYTHONPATH 中
export PYTHONPATH=$(pwd):$PYTHONPATH

vllm serve Qwen/Qwen2.5-7B-Instruct \
    --host 0.0.0.0 \
    --port 8000 \
    --enable-prefix-caching \
    --enable-prompt-tokens-details \
    --middleware vllm_token_tracker.middleware:token_tracking_middleware
```

**关键参数说明：**
- `--enable-prefix-caching`：启用 prefix cache（缓存相同前缀的 KV cache）
- `--enable-prompt-tokens-details`：在响应中返回 `prompt_tokens_details`（包含 `cached_tokens`）
- `--middleware`：挂载 token 统计中间件

### 4. 启动管理 API（可选）

```bash
python -m vllm_token_tracker.admin_api --port 8080 --db token_usage.db
```

管理 API 提供：
- `GET /api/stats/overview` - 所有用户统计概览
- `GET /api/users/{user_id}/stats` - 单个用户统计
- `GET /api/users/{user_id}/records` - 用户请求明细
- `GET /api/records` - 所有请求明细
- `GET /api/report` - 格式化文本报告
- `GET /docs` - Swagger API 文档

## 📁 项目结构

```
vllm_token_tracker/
├── middleware.py      # 核心：FastAPI 中间件 + 数据库层
├── admin_api.py       # 管理 API（RESTful 查询接口）
├── __init__.py        # 模块导出
start_vllm.sh          # Linux/Mac 启动脚本
start_vllm.ps1         # Windows PowerShell 启动脚本
api_keys.json          # API Key 到用户的映射配置
requirements.txt       # Python 依赖
README.md              # 本文档
```

## 🔧 使用方式

### 方式 1：vLLM Middleware（最简单）

直接通过 `--middleware` 参数挂载，无需修改代码：

```bash
vllm serve <model> \
    --enable-prefix-caching \
    --enable-prompt-tokens-details \
    --middleware vllm_token_tracker.middleware:token_tracking_middleware
```

### 方式 2：自定义服务器

使用 `custom_server.py` 完全控制服务器行为：

```bash
python custom_server.py \
    --model Qwen/Qwen2.5-7B-Instruct \
    --port 8000 \
    --enable-prefix-caching \
    --db-path token_usage.db
```

### 方式 3：在代码中集成

```python
from fastapi import FastAPI
from vllm_token_tracker.middleware import token_tracking_middleware

app = FastAPI()

# 挂载 token 统计中间件
app.middleware("http")(token_tracking_middleware)

# ... 其他路由 ...
```

## 📈 查询统计结果

### 通过管理 API

```bash
# 所有用户概览
curl http://localhost:8080/api/stats/overview?days=7

# 单个用户统计
curl http://localhost:8080/api/users/user_001/stats?days=7

# 用户请求明细
curl http://localhost:8080/api/users/user_001/records?limit=10

# 文本报告
curl http://localhost:8080/api/report?days=7
```

### 通过 Python 代码

```python
from vllm_token_tracker.middleware import get_db, print_usage_report

db = get_db("token_usage.db")

# 打印报告
print_usage_report(db, days=7)

# 查询单个用户
stats = db.get_user_usage_stats("user_001", days=7)
print(f"缓存命中率: {stats['cache_hit_rate']}%")
print(f"实际计算 tokens: {stats['total_computed_tokens']}")

# 查询所有用户
all_stats = db.get_all_users_stats(days=7)
for user in all_stats:
    print(f"{user['user_id']}: {user['total_tokens']} tokens, "
          f"缓存命中 {user['total_cached_tokens']} ({user['cache_hit_rate']}%)")
```

## 🔍 缓存命中（Prefix Cache Hit）

### 什么是 Prefix Cache？

vLLM 的 prefix cache 会缓存相同前缀 prompt 的 KV cache。当多个请求有相同前缀时，可以直接复用已计算的 KV cache，避免重复计算。

### 如何触发缓存命中？

```python
# 请求 1：首次请求，无缓存命中
prompt1 = "以下是一篇关于 Python 编程的文章：\n\nPython 是一种..."
# cached_tokens = 0

# 请求 2：相同前缀，命中缓存
prompt2 = "以下是一篇关于 Python 编程的文章：\n\nPython 是一种..."
# cached_tokens = prompt1 的 token 数（全部命中）

# 请求 3：部分相同前缀，部分命中
prompt3 = "以下是一篇关于 Python 编程的文章：\n\nJava 是一种..."
# cached_tokens = 前缀部分的 token 数
```

### 缓存命中率的意义

- **高命中率**：说明 prefix cache 生效，减少了重复计算，提升了吞吐量
- **低命中率**：说明请求差异较大，cache 效果有限

## ⚙️ 配置说明

### API Key 映射

编辑 `api_keys.json`：

```json
{
    "sk-your-api-key": {
        "user_id": "unique_user_id",
        "display_name": "显示名称"
    }
}
```

### 数据库路径

默认存储在 `token_usage.db`，可通过环境变量或参数修改：

```bash
# 环境变量
export DB_PATH=/data/token_usage.db

# 命令行参数
python -m vllm_token_tracker.admin_api --db /data/token_usage.db
```

## 📊 数据库表结构

```sql
-- 用户表
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    api_key TEXT UNIQUE,
    display_name TEXT,
    created_at TIMESTAMP
);

-- Token 使用记录表
CREATE TABLE token_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    model TEXT,
    endpoint TEXT,
    
    -- Token 统计
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    
    -- 缓存统计（核心）
    cached_tokens INTEGER,     -- 命中缓存的 token 数
    computed_tokens INTEGER,   -- 实际计算的 token 数
    
    -- 请求详情
    prompt_preview TEXT,
    latency_ms REAL,
    status_code INTEGER,
    created_at TIMESTAMP
);
```

## 🧪 测试

```bash
# 1. 启动 vLLM 服务
./start_vllm.sh

# 2. 启动管理 API
python -m vllm_token_tracker.admin_api --port 8080

# 3. 发送测试请求
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-user-001" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen/Qwen2.5-7B-Instruct",
    "messages": [{"role": "user", "content": "你好"}],
    "max_tokens": 100
  }'

# 4. 查看统计
curl http://localhost:8080/api/stats/overview
```

## ⚠️ 注意事项

1. **必须启用 `--enable-prompt-tokens-details`**：否则 `cached_tokens` 不会出现在响应中
2. **必须启用 `--enable-prefix-caching`**：否则 prefix cache 不会生效
3. **PYTHONPATH**：确保项目根目录在 PYTHONPATH 中，否则 middleware 无法导入
4. **并发安全**：数据库使用 WAL 模式，支持高并发读写
5. **流式响应**：中间件会缓冲流式响应以提取 usage 信息，可能增加少量延迟
