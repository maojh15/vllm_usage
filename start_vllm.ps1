# vLLM 服务端启动脚本 - 带 Token 使用量统计 (Windows PowerShell)
#
# 使用方法:
#   .\start_vllm.ps1

$ErrorActionPreference = "Stop"

# ==================== 配置 ====================
$MODEL = if ($env:MODEL) { $env:MODEL } else { "Qwen/Qwen2.5-7B-Instruct" }
$HOST = if ($env:HOST) { $env:HOST } else { "0.0.0.0" }
$PORT = if ($env:PORT) { [int]$env:PORT } else { 8000 }
$GPU_MEMORY = if ($env:GPU_MEMORY_UTILIZATION) { [double]$env:GPU_MEMORY_UTILIZATION } else { 0.9 }
$TP_SIZE = if ($env:TENSOR_PARALLEL_SIZE) { [int]$env:TENSOR_PARALLEL_SIZE } else { 1 }
$MAX_LEN = if ($env:MAX_MODEL_LEN) { [int]$env:MAX_MODEL_LEN } else { 4096 }
$DB_PATH = if ($env:DB_PATH) { $env:DB_PATH } else { "token_usage.db" }

# ==================== 确保模块可导入 ====================
$PROJECT_ROOT = (Get-Item $PSScriptDirectory).FullName
$env:PYTHONPATH = "${PROJECT_ROOT};${env:PYTHONPATH}"

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "🚀 vLLM Server with Token Usage Tracking" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "Model:              $MODEL"
Write-Host "Host:               ${HOST}:${PORT}"
Write-Host "GPU Memory Util:    $GPU_MEMORY"
Write-Host "Tensor Parallel:    $TP_SIZE"
Write-Host "Max Model Len:      $MAX_LEN"
Write-Host "Database:           $DB_PATH"
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""

# ==================== 激活 conda 环境并启动 ====================
# 根据你的 conda 环境名称修改
$CONDA_ENV = "vllm_py11"

Write-Host "Activating conda environment: $CONDA_ENV" -ForegroundColor Yellow

# 方式 1: 直接使用 conda run
conda run -n $CONDA_ENV python -m vllm.entrypoints.openai.api_server `
    --model $MODEL `
    --host $HOST `
    --port $PORT `
    --gpu-memory-utilization $GPU_MEMORY `
    --tensor-parallel-size $TP_SIZE `
    --max-model-len $MAX_LEN `
    --enable-prompt-tokens-details `
    --middleware vllm_token_tracker.middleware:token_tracking_middleware
