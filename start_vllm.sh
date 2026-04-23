#!/bin/bash
# vLLM 服务端启动脚本 - 带 Token 使用量统计
#
# 使用方法:
#   chmod +x start_vllm.sh
#   ./start_vllm.sh

set -e

# ==================== 配置 ====================
MODEL="${MODEL:-"D:\hg_model\Qwen3.6-27B"}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8015}"
GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.8}"
TENSOR_PARALLEL_SIZE="${TENSOR_PARALLEL_SIZE:-1}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-262144}"
MAX_NUM_SEQS="${MAX_NUM_SEQS:-64}"
DB_PATH="${DB_PATH:-data/token_usage/token_usage.db}"
API_KEYS_FILE="${API_KEYS_FILE:-api_keys.json}"

# ==================== 确保模块可导入 ====================
# 将项目根目录加入 PYTHONPATH
PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
DB_FULL_PATH="${PROJECT_ROOT}/${DB_PATH}"
mkdir -p "$(dirname "${DB_FULL_PATH}")"
export PYTHONPATH="${PROJECT_ROOT}:${PYTHONPATH}"
export VLLM_TOKEN_TRACKER_DB_PATH="${DB_FULL_PATH}"
export VLLM_TOKEN_TRACKER_API_KEYS_FILE="${PROJECT_ROOT}/${API_KEYS_FILE}"

echo "=============================================="
echo "🚀 vLLM Server with Token Usage Tracking"
echo "=============================================="
echo "Model:              ${MODEL}"
echo "Host:               ${HOST}:${PORT}"
echo "GPU Memory Util:    ${GPU_MEMORY_UTILIZATION}"
echo "Tensor Parallel:    ${TENSOR_PARALLEL_SIZE}"
echo "Max Model Len:      ${MAX_MODEL_LEN}"
echo "Max Num Seqs:       ${MAX_NUM_SEQS}"
echo "Database:           ${DB_FULL_PATH}"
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
    --enable-force-include-usage \
    --max-num-seqs "${MAX_NUM_SEQS}" \
    --enable-prefix-caching --enable-chunked-prefill \
    --enable-auto-tool-choice --tool-call-parser qwen3_coder \
    --reasoning-parser qwen3 \
    --served-model-name qwen3.6-27b \
    --speculative-config '{"method":"qwen3_next_mtp","num_speculative_tokens":4}' \
    --middleware vllm_token_tracker.middleware.token_tracking_middleware
