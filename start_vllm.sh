#!/bin/bash
# vLLM 服务端启动脚本 - 带 Token 使用量统计
#
# 使用方法:
#   chmod +x start_vllm.sh
#   ./start_vllm.sh

set -e

# ==================== 配置 ====================
MODEL="${MODEL:-Qwen/Qwen2.5-7B-Instruct}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.9}"
TENSOR_PARALLEL_SIZE="${TENSOR_PARALLEL_SIZE:-1}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-4096}"
DB_PATH="${DB_PATH:-token_usage.db}"
API_KEYS_FILE="${API_KEYS_FILE:-api_keys.json}"

# ==================== 确保模块可导入 ====================
# 将项目根目录加入 PYTHONPATH
PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="${PROJECT_ROOT}:${PYTHONPATH}"

echo "=============================================="
echo "🚀 vLLM Server with Token Usage Tracking"
echo "=============================================="
echo "Model:              ${MODEL}"
echo "Host:               ${HOST}:${PORT}"
echo "GPU Memory Util:    ${GPU_MEMORY_UTILIZATION}"
echo "Tensor Parallel:    ${TENSOR_PARALLEL_SIZE}"
echo "Max Model Len:      ${MAX_MODEL_LEN}"
echo "Database:           ${DB_PATH}"
echo "API Keys File:      ${API_KEYS_FILE}"
echo "=============================================="
echo ""

# ==================== 启动 vLLM ====================
vllm serve "${MODEL}" \
    --host "${HOST}" \
    --port "${PORT}" \
    --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION}" \
    --tensor-parallel-size "${TENSOR_PARALLEL_SIZE}" \
    --max-model-len "${MAX_MODEL_LEN}" \
    --enable-prompt-tokens-details \
    --middleware vllm_token_tracker.middleware:token_tracking_middleware
