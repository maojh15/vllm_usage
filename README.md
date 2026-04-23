# vLLM Token Usage Tracker

基于 API Key 的 vLLM 鉴权代理与 Token 用量追踪中间件。按用户统计 prompt / completion token、prefix cache 命中率，并附带独立的 Admin API 与可视化 Dashboard。兼容 OpenAI 流式 / 非流式接口。

## 功能概览

| 功能 | 说明 |
|------|------|
| **API Key 鉴权** | 基于 `api_keys.json` 管理用户，非法 key 直接返回 `401` |
| **Token 用量追踪** | 记录 prompt / completion / total tokens，支持按用户聚合 |
| **Prefix Cache 统计** | 追踪 `cached_tokens`，自动计算 `computed_tokens` 与 cache hit rate |
| **流式兼容** | 同时支持非流式与 SSE 流式（`stream_options.include_usage`） |
| **Admin API** | FastAPI 服务，提供用户统计、时序数据、CSV 导出等 REST 接口 |
| **可视化 Dashboard** | 内置 HTML 管理面板，开箱即用 |
| **多端点追踪** | `/v1/chat/completions`、`/v1/completions`、`/v1/responses` 等 |
| **环境配置** | 所有参数可通过环境变量覆盖 |

## 架构

```
Client ──► vLLM Server (with middleware) ──► SQLite (token_usage.db)
                    │
                    └──► Admin API (FastAPI, port 8080) ──► Dashboard / CSV / REST
```

中间件 `token_tracking_middleware` 以 ASGI middleware 形式挂载在 vLLM 内部，对每个请求执行鉴权 → 记录 → 回写数据库，对正常推理流程零侵入。

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置 API Key

编辑 `api_keys.json`：

```json
{
  "sk-your-key-here": {
    "user_id": "user_001",
    "display_name": "Example User"
  }
}
```

### 3. 启动 vLLM 服务

#### Windows (PowerShell)

```powershell
.\start_vllm.ps1
```

#### Linux / macOS

```bash
chmod +x start_vllm.sh
./start_vllm.sh
```

#### 跨平台 Python 启动器

```bash
python custom_server.py --model /path/to/your/model --port 8000 --served-model-name my-model
```

> 所有启动方式均自动挂载 `--enable-prefix-caching`、`--enable-prompt-tokens-details`、`--enable-force-include-usage` 和中间件。

### 4. 启动 Admin API

```bash
python -m vllm_token_tracker.admin_api --port 8080 --db data/token_usage/token_usage.db
```

打开浏览器访问 `http://localhost:8080/dashboard` 即可查看可视化面板。

![Admin Dashboard](docs/screenshots/dashboard.png)

## 环境变量配置

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `VLLM_TOKEN_TRACKER_DB_PATH` | `data/token_usage/token_usage.db` | SQLite 数据库路径 |
| `VLLM_TOKEN_TRACKER_API_KEYS_FILE` | `api_keys.json` | API Key 配置文件路径 |
| `VLLM_TOKEN_TRACKER_REQUIRE_API_KEY` | `true` | 是否强制鉴权（`false` / `0` 关闭） |
| `VLLM_TOKEN_TRACKER_REQUEST_PREVIEW_CHARS` | `200` | 请求/响应预览截取字符数 |
| `VLLM_TOKEN_TRACKER_PUBLIC_PATHS` | *(内置列表)* | 逗号分隔的免鉴权路径 |

## Admin API

> Base URL: `http://localhost:8080`

### 端点列表

| Method | Path | 说明 |
|--------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/stats/overview` | 所有用户聚合统计 |
| GET | `/api/stats/timeseries` | 时序用量数据（按小时 / 天） |
| GET | `/api/users/{user_id}/stats` | 单用户聚合统计 |
| GET | `/api/users/{user_id}/records` | 单用户请求明细 |
| GET | `/api/records` | 全局请求明细 |
| GET | `/api/export.csv` | 导出 CSV |
| GET | `/api/report` | 终端格式汇总报告 |

### 时间过滤参数

所有统计接口支持以下时间过滤参数：

| 参数 | 类型 | 说明 |
|------|------|------|
| `days` | `int` | 查询最近 N 天（默认 7） |
| `range` | `string` | 预设范围：`today` / `yesterday` / `last24h` / `7d` / `30d` / `90d` |
| `start_time` | `ISO 8601` | 自定义起始时间 |
| `end_time` | `ISO 8601` | 自定义结束时间 |

### 使用示例

```bash
# 查看最近 7 天所有用户统计
curl "http://localhost:8080/api/stats/overview?days=7"

# 查看单用户今日用量
curl "http://localhost:8080/api/users/user_001/stats?range=today"

# 获取时序数据（按小时）
curl "http://localhost:8080/api/stats/timeseries?bucket=hour&days=1"

# 导出 CSV
curl "http://localhost:8080/api/export.csv?days=30" -o usage.csv
```

## 数据库模式

### `users` 表

| 字段 | 类型 | 说明 |
|------|------|------|
| `user_id` | TEXT (PK) | 用户唯一标识 |
| `api_key` | TEXT (UNIQUE) | 对应的 API Key |
| `display_name` | TEXT | 显示名称 |
| `created_at` | TIMESTAMP | 创建时间 |
| `updated_at` | TIMESTAMP | 更新时间 |

### `token_usage` 表

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | INTEGER (PK) | 自增主键 |
| `user_id` | TEXT (FK) | 关联用户 |
| `request_id` | TEXT | 请求唯一标识 |
| `model` | TEXT | 模型名称 |
| `endpoint` | TEXT | 请求端点路径 |
| `prompt_tokens` | INTEGER | 输入 token 数 |
| `completion_tokens` | INTEGER | 输出 token 数 |
| `total_tokens` | INTEGER | 总 token 数 |
| `cached_tokens` | INTEGER | 命中 prefix cache 的 token |
| `computed_tokens` | INTEGER | `max(prompt_tokens - cached_tokens, 0)` |
| `prompt_preview` | TEXT | 请求内容预览 |
| `response_preview` | TEXT | 响应内容预览 |
| `latency_ms` | REAL | 请求延迟（毫秒） |
| `status_code` | INTEGER | HTTP 状态码 |
| `created_at` | TIMESTAMP | 记录时间 |

## 测试

启动 vLLM 服务和管理 API 后运行：

```bash
python test_tracking.py
```

测试脚本会验证以下场景：

1. 未携带 API Key → 返回 `401`
2. 合法 Key → 正常响应
3. 非流式请求 → 返回 usage 字段
4. 流式请求 → SSE 末尾返回 usage
5. 重复 prompt → `cached_tokens` > 0
6. Admin API → 可查询聚合统计

可通过环境变量覆盖测试地址：

```bash
VLLM_BASE_URL=http://localhost:8000 ADMIN_BASE_URL=http://localhost:8080 python test_tracking.py
```

## 项目结构

```
.
├── api_keys.json                      # API Key → 用户映射配置
├── custom_server.py                   # 跨平台 Python 启动器
├── requirements.txt                   # Python 依赖
├── start_vllm.ps1                     # Windows PowerShell 启动脚本
├── start_vllm.sh                      # Linux / macOS 启动脚本
├── test_tracking.py                   # 联调测试脚本
├── data/
│   └── token_usage/
│       └── token_usage.db             # SQLite 数据库（运行时生成）
└── vllm_token_tracker/
    ├── __init__.py                    # 包导出
    ├── middleware.py                  # ASGI 中间件：鉴权 + 追踪 + 数据库
    ├── admin_api.py                   # Admin API + Dashboard 服务
    └── static/
        └── admin_dashboard.html       # 可视化 Dashboard
```

## License

Private / Internal Use
