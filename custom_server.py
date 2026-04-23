#!/usr/bin/env python3
"""
自定义 vLLM API 服务器 - 集成 Token 使用量统计

这是最灵活的集成方式，完全控制 middleware 和 API 路由。

启动:
  python custom_server.py --model Qwen/Qwen2.5-7B-Instruct --port 8000
"""

import argparse
import asyncio
import importlib
import sys
import uvicorn
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from vllm import AsyncEngineArgs, AsyncLLMEngine
from vllm.entrypoints.openai.api_server import (
    build_async_engine_client,
    create_openai_api_router,
)
from vllm.entrypoints.openai.cli_args import make_uvicorn_kwargs


# 导入我们的 token 统计中间件
sys.path.insert(0, ".")
from vllm_token_tracker.middleware import (
    token_tracking_middleware,
    get_db,
    print_usage_report,
)
from vllm_token_tracker.admin_api import create_admin_app


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时
    print("\n🚀 vLLM API Server with Token Tracking starting...")
    print("=" * 50)

    yield

    # 关闭时打印报告
    print("\n" + "=" * 50)
    print("📊 Server shutting down, printing usage report...")
    print("=" * 50)
    print_usage_report()


def create_app(args):
    """创建完整的 API 应用"""
    app = FastAPI(
        title="vLLM API Server with Token Tracking",
        lifespan=lifespan,
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ==================== Token 统计中间件 ====================
    # 注意: middleware 的顺序很重要，统计 middleware 应该在外层
    app.middleware("http")(token_tracking_middleware)

    # ==================== vLLM OpenAI API 路由 ====================
    from vllm.entrypoints.openai.chat_completion.api_router import (
        register_chat_completion_route,
    )
    from vllm.entrypoints.openai.completion.api_router import (
        register_completion_route,
    )
    from vllm.entrypoints.openai.models.api_router import (
        register_model_route,
    )

    # 创建 vLLM 引擎
    engine_args = AsyncEngineArgs(
        model=args.model,
        tokenizer=args.tokenizer,
        quantization=args.quantization,
        config_format=args.config_format,
        config_override=args.config_override,
        trust_remote_code=args.trust_remote_code,
        dtype=args.dtype,
        max_model_len=args.max_model_len,
        worker_use_ray=args.worker_use_ray,
        pipeline_parallel_size=args.pipeline_parallel_size,
        tensor_parallel_size=args.tensor_parallel_size,
        enable_prefix_caching=args.enable_prefix_caching,
        disable_log_stats=args.disable_log_stats,
        revision=args.revision,
        code_revision=args.code_revision,
        rope_scaling=args.rope_scaling,
        rope_theta=args.rope_theta,
        skip_tokenizer_init=args.skip_tokenizer_init,
        tokenizer_mode=args.tokenizer_mode,
        seed=args.seed,
        served_model_name=args.served_model_name,
        enrollment_count=args.enrollment_count,
        enrollment_rank=args.enrollment_rank,
        enable_chunked_prefill=args.enable_chunked_prefill,
        max_num_batched_tokens=args.max_num_batched_tokens,
        max_num_seqs=args.max_num_seqs,
        max_logprobs=args.max_logprobs,
        quantization_param_path=args.quantization_param_path,
        enforce_eager=args.enforce_eager,
        early_stopping=args.early_stopping,
        igpu_id=args.igpu_id,
        log_stats=args.log_stats,
        image_input_type=args.image_input_type,
        image_feature_brace=args.image_feature_brace,
        vision_encoder_hidden_states=args.vision_encoder_hidden_states,
    )

    engine_client = build_async_engine_client(engine_args, args.engine_use_client)

    # 注册路由
    register_chat_completion_route(
        app, engine_client,
        chat_template=args.chat_template,
        response_role=args.response_role,
        lora_modules=args.lora_modules,
        prompt_adapters=args.prompt_adapters,
        chat_template_content_format=args.chat_template_content_format,
        enable_prompt_tokens_details=True,  # 关键：启用缓存 token 详情
        enable_force_include_usage=args.enable_force_include_usage,
    )
    register_completion_route(
        app, engine_client,
        response_role=args.response_role,
        enable_prompt_tokens_details=True,  # 关键：启用缓存 token 详情
        enable_force_include_usage=args.enable_force_include_usage,
    )
    register_model_route(app, engine_client, skip_version_check=True)

    # ==================== 管理 API ====================
    admin_app = create_admin_app(args.db_path)
    app.mount("/admin", admin_app)

    return app


def parse_args():
    parser = argparse.ArgumentParser(description="Custom vLLM Server with Token Tracking")

    # 模型参数
    parser.add_argument("--model", type=str, default="Qwen/Qwen2.5-7B-Instruct")
    parser.add_argument("--tokenizer", type=str, default=None)
    parser.add_argument("--revision", type=str, default=None)
    parser.add_argument("--code-revision", type=str, default=None)
    parser.add_argument("--tokenizer-mode", type=str, default="auto")
    parser.add_argument("--trust-remote-code", action="store_true")
    parser.add_argument("--allowed-modifiers", type=str, default=None)
    parser.add_argument("--config-format", type=str, default=None)
    parser.add_argument("--config-override", type=str, default=None)

    # 并行参数
    parser.add_argument("--distributed-executor-backend", type=str, default=None)
    parser.add_argument("--worker-use-ray", action="store_true")
    parser.add_argument("--pipeline-parallel-size", type=int, default=1)
    parser.add_argument("--tensor-parallel-size", type=int, default=1)
    parser.add_argument("--enable-prefix-caching", action="store_true")

    # 性能参数
    parser.add_argument("--max-model-len", type=int, default=4096)
    parser.add_argument("--max-num-seqs", type=int, default=256)
    parser.add_argument("--max-num-batched-tokens", type=int, default=None)
    parser.add_argument("--max-logprobs", type=int, default=20)
    parser.add_argument("--quantization", type=str, default=None)
    parser.add_argument("--quantization-param-path", type=str, default=None)
    parser.add_argument("--kv-cache-dtype", type=str, default="auto")
    parser.add_argument("--enforce-eager", action="store_true")
    parser.add_argument("--early-stopping", type=int, default=-1)
    parser.add_argument("--ignore-eos-on-eof", action="store_true")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--dtype", type=str, default="auto")
    parser.add_argument("--load-format", type=str, default="auto")
    parser.add_argument("--disable-log-stats", action="store_true")
    parser.add_argument("--disable-log-requests", action="store_true")
    parser.add_argument("--log-stats", type=str, default=None)

    # 服务参数
    parser.add_argument("--host", type=str, default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--ssl-keyfile", type=str, default=None)
    parser.add_argument("--ssl-certfile", type=str, default=None)
    parser.add_argument("--ssl-ca-certs", type=str, default=None)
    parser.add_argument("--ssl-cert-reqs", type=int, default=0)
    parser.add_argument("--root-path", type=str, default=None)
    parser.add_argument("--chat-template", type=str, default=None)
    parser.add_argument("--response-role", type=str, default="assistant")
    parser.add_argument("--api-key", type=str, default=None, action="append")
    parser.add_argument("--served-model-name", type=str, default=None, action="append")
    parser.add_argument("--endpoint-skip-tokenizer-init", dest="skip_tokenizer_init",
                        action="store_true", default=False)

    # Token 统计参数
    parser.add_argument("--db-path", type=str, default="token_usage.db",
                        help="SQLite database path for token usage tracking")
    parser.add_argument("--enable-force-include-usage", action="store_true", default=False)

    # 其他
    parser.add_argument("--enable-chunked-prefill", action="store_true", default=False)
    parser.add_argument("--gather-tensor-parallel-individual-weight-hooks",
                        type=str, default=None, action="append")
    parser.add_argument("--model-locale", type=str, default=None)
    parser.add_argument("--enable-prompt-tokens-details", action="store_true", default=True)
    parser.add_argument("--chat-template-content-format", type=str, default="string")
    parser.add_argument("--lora-modules", type=str, default=None, action="append")
    parser.add_argument("--prompt-adapters", type=str, default=None, action="append")
    parser.add_argument("--engine-use-client", action="store_true", default=False)
    parser.add_argument("--igpu-id", type=int, default=None)
    parser.add_argument("--rope-scaling", type=str, default=None)
    parser.add_argument("--rope-theta", type=float, default=None)
    parser.add_argument("--enrollment-count", type=int, default=None)
    parser.add_argument("--enrollment-rank", type=int, default=None)
    parser.add_argument("--image-input-type", type=str, default=None)
    parser.add_argument("--image-feature-brace", type=str, default=None)
    parser.add_argument("--vision-encoder-hidden-states", action="store_true", default=False)

    return parser.parse_args()


def main():
    args = parse_args()

    print("\n" + "=" * 60)
    print("🚀 Custom vLLM Server with Token Usage Tracking")
    print("=" * 60)
    print(f"Model:              {args.model}")
    print(f"Host:               {args.host}:{args.port}")
    print(f"Prefix Caching:     {'Enabled' if args.enable_prefix_caching else 'Disabled'}")
    print(f"Cache Details:      Enabled (prompt_tokens_details)")
    print(f"Database:           {args.db_path}")
    print(f"Admin API:          http://{args.host}:{args.port}/admin/docs")
    print("=" * 60 + "\n")

    app = create_app(args)

    config = uvicorn.Config(
        app,
        host=args.host,
        port=args.port,
        ssl_keyfile=args.ssl_keyfile,
        ssl_certfile=args.ssl_certfile,
        ssl_ca_certs=args.ssl_ca_certs,
        ssl_cert_reqs=args.ssl_cert_reqs,
        log_level="info",
    )
    server = uvicorn.Server(config)
    server.run()


if __name__ == "__main__":
    main()
