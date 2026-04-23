# vLLM Token Usage Tracker

这个项目的目标很简单:

1. 用 `api_keys.json` 管理用户身份。
2. 没有合法 API key 的请求直接拒绝。
3. 对每个用户记录输入 token、输出 token、总 token。
4. 单独记录 prefix cache 命中的 `cached_tokens`，并计算 `computed_tokens`。
5. 兼容非流式和流式 OpenAI 接口。

## 文件说明

```text
vllm_token_tracker/
  middleware.py   核心中间件、鉴权、数据库、统计逻辑
  admin_api.py    管理查询 API
  __init__.py     包导出
start_vllm.ps1    Windows 启动脚本
start_vllm.sh     Linux / macOS 启动脚本
test_tracking.py  联调测试脚本
api_keys.json     API key -> user 映射
```

## API key 配置

`api_keys.json` 格式:

```json
{
  "sk-example-key": {
    "user_id": "user_001",
    "display_name": "Example User"
  }
}
```

## 启动 vLLM

要求:

1. 开启 `--enable-prefix-caching`
2. 开启 `--enable-prompt-tokens-details`
3. 开启 `--enable-force-include-usage`
4. 挂载中间件 `vllm_token_tracker.middleware.token_tracking_middleware`

### Windows

```powershell
.\start_vllm.ps1
```

### Linux / macOS

```bash
chmod +x start_vllm.sh
./start_vllm.sh
```

## 启动管理 API

```bash
python -m vllm_token_tracker.admin_api --port 8080 --db data/token_usage/token_usage.db
```

接口:

- `GET /api/health`
- `GET /api/stats/overview`
- `GET /api/users/{user_id}/stats`
- `GET /api/users/{user_id}/records`
- `GET /api/records`
- `GET /api/report`

## 测试

先启动 vLLM 和管理 API，再运行:

```bash
python test_tracking.py
```

这个脚本会验证:

1. 未带 API key 会返回 `401`
2. 合法 key 可以正常访问
3. 非流式 usage 能返回
4. 流式 usage 能返回
5. 重复 prompt 能看到 `cached_tokens`
6. 管理 API 能读到聚合结果

## 数据库字段

`token_usage` 表重点字段:

- `prompt_tokens`
- `completion_tokens`
- `total_tokens`
- `cached_tokens`
- `computed_tokens`
- `user_id`
- `model`
- `endpoint`
- `latency_ms`
- `status_code`

其中:

- `cached_tokens` 表示命中 prefix cache 的输入 token
- `computed_tokens = max(prompt_tokens - cached_tokens, 0)`
