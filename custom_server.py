#!/usr/bin/env python3
"""
Cross-platform Python launcher for vLLM + token tracking middleware.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

DEFAULT_DB_PATH = "data/token_usage/token_usage.db"


def build_command(args: argparse.Namespace) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "vllm",
        "serve",
        args.model,
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--gpu-memory-utilization",
        str(args.gpu_memory_utilization),
        "--tensor-parallel-size",
        str(args.tensor_parallel_size),
        "--max-model-len",
        str(args.max_model_len),
        "--max-num-seqs",
        str(args.max_num_seqs),
        "--enable-prompt-tokens-details",
        "--enable-force-include-usage",
        "--enable-prefix-caching",
        "--enable-chunked-prefill",
        "--served-model-name",
        args.served_model_name,
        "--middleware",
        "vllm_token_tracker.middleware.token_tracking_middleware",
    ]

    if args.dtype:
        cmd.extend(["--dtype", args.dtype])

    if args.quantization:
        cmd.extend(["--quantization", args.quantization])

    if args.reasoning_parser:
        cmd.extend(["--reasoning-parser", args.reasoning_parser])

    if args.enable_auto_tool_choice:
        cmd.extend(
            [
                "--enable-auto-tool-choice",
                "--tool-call-parser",
                args.tool_call_parser,
            ]
        )

    if args.speculative_method and args.speculative_tokens > 0:
        cmd.extend(
            [
                "--speculative-config.method",
                args.speculative_method,
                "--speculative-config.num_speculative_tokens",
                str(args.speculative_tokens),
            ]
        )

    if args.vllm_config:
        for config_item in args.vllm_config:
            cmd.extend(["--vllm-config", config_item])

    return cmd


def main():
    parser = argparse.ArgumentParser(description="Launch vLLM with token tracking.")
    parser.add_argument("--model", required=True)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--gpu-memory-utilization", type=float, default=0.8)
    parser.add_argument("--tensor-parallel-size", type=int, default=1)
    parser.add_argument("--max-model-len", type=int, default=262144)
    parser.add_argument("--max-num-seqs", type=int, default=64)
    parser.add_argument("--served-model-name", default="tracked-model")
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH)
    parser.add_argument("--api-keys-file", default="api_keys.json")
    parser.add_argument("--dtype", default="", help="Precision dtype (e.g. auto, bfloat16, float16)")
    parser.add_argument("--quantization", default="", help="Quantization method (e.g. awq, gptq, squeellm)")
    parser.add_argument("--reasoning-parser", default="", help="Reasoning parser for CoT models (e.g. qwen3, deepseek_r1)")
    parser.add_argument("--enable-auto-tool-choice", action="store_true")
    parser.add_argument("--tool-call-parser", default="qwen3_coder")
    parser.add_argument("--speculative-method", default="")
    parser.add_argument("--speculative-tokens", type=int, default=0)
    parser.add_argument("--vllm-config", action="append", default=[], help="Extra vllm-config key=value pairs (repeatable)")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root) + os.pathsep + env.get("PYTHONPATH", "")
    db_path = Path(args.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    env["VLLM_TOKEN_TRACKER_DB_PATH"] = str(db_path)
    env["VLLM_TOKEN_TRACKER_API_KEYS_FILE"] = str(
        (project_root / args.api_keys_file).resolve()
    )

    cmd = build_command(args)
    print("Launching:")
    print(" ".join(cmd))
    subprocess.run(cmd, env=env, check=True)


if __name__ == "__main__":
    main()
