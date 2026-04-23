# vLLM 服务端启动脚本 - 带 Token 使用量统计 (Windows PowerShell)
#
# 使用方法:
#   .\start_vllm.ps1

$ErrorActionPreference = "Stop"

# ==================== 配置 ====================
$MODEL = "D:\hg_model\Qwen3.6-27B"
$SERVER_HOST = "0.0.0.0"
$PORT = 8015
$GPU_MEMORY = 0.8
$TP_SIZE = 1
$MAX_LEN = 262144
$MAX_NUM_SEQS = 64
$DB_PATH = "data/token_usage/token_usage.db"
$API_KEYS_FILE = "api_keys.json"

# ==================== 确保模块可导入 ====================
$PROJECT_ROOT = if ($PSScriptDirectory) { $PSScriptDirectory } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$DB_FULL_PATH = Join-Path $PROJECT_ROOT $DB_PATH
$DB_DIR = Split-Path -Parent $DB_FULL_PATH
if (-not (Test-Path $DB_DIR)) {
    New-Item -ItemType Directory -Path $DB_DIR -Force | Out-Null
}
$env:PYTHONPATH = "${PROJECT_ROOT};${env:PYTHONPATH}"
$env:VLLM_TOKEN_TRACKER_DB_PATH = $DB_FULL_PATH
$env:VLLM_TOKEN_TRACKER_API_KEYS_FILE = (Join-Path $PROJECT_ROOT $API_KEYS_FILE)

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "🚀 vLLM Server with Token Usage Tracking" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "Model:              $MODEL"
Write-Host "Host:               ${SERVER_HOST}:${PORT}"
Write-Host "GPU Memory Util:    $GPU_MEMORY"
Write-Host "Tensor Parallel:    $TP_SIZE"
Write-Host "Max Model Len:      $MAX_LEN"
Write-Host "Max Num Seqs:       $MAX_NUM_SEQS"
Write-Host "Database:           $DB_FULL_PATH"
Write-Host "API Keys File:      $API_KEYS_FILE"
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""

# ==================== 激活 conda 环境并启动 ====================
$CONDA_ENV = "vllm_py11"

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "Activating conda environment: $CONDA_ENV" -ForegroundColor Yellow
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""

$VLLM_ARGS = @(
    "run"
    "--no-capture-output"
    "-n"
    $CONDA_ENV
    "vllm"
    "serve"
    $MODEL
    "--host"
    $SERVER_HOST
    "--port"
    "$PORT"
    "--gpu-memory-utilization"
    "$GPU_MEMORY"
    "--tensor-parallel-size"
    "$TP_SIZE"
    "--max-model-len"
    "$MAX_LEN"
    "--max-num-seqs"
    "$MAX_NUM_SEQS"
    "--enable-prompt-tokens-details"
    "--enable-force-include-usage"
    "--enable-prefix-caching"
    "--enable-chunked-prefill"
    "--enable-auto-tool-choice"
    "--tool-call-parser"
    "qwen3_coder"
    "--reasoning-parser"
    "qwen3"
    "--served-model-name"
    "qwen3.6-27b"
    "--speculative-config.method"
    "qwen3_next_mtp"
    "--speculative-config.num_speculative_tokens"
    "4"
    "--middleware"
    "vllm_token_tracker.middleware.token_tracking_middleware"
)

Write-Host "Launching command:" -ForegroundColor Yellow
Write-Host ("conda " + ($VLLM_ARGS -join " ")) -ForegroundColor DarkGray
Write-Host ""

& conda @VLLM_ARGS
