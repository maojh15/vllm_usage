#!/usr/bin/env python3
"""
Smoke test for token tracking.
"""

import json
import os
import time

import requests

VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "http://localhost:8000")
ADMIN_BASE_URL = os.getenv("ADMIN_BASE_URL", "http://localhost:8080")
MODEL_NAME = os.getenv("VLLM_MODEL_NAME", "qwen3.6-27b")

API_KEYS = {
    "admin": "sk-admin-123pfn09q3nklansd;lkgpsin",
    "user_b": "sk-user-002",
    "user_c": "sk-user-003",
}

TEST_MESSAGES = [
    [{"role": "user", "content": "请用一句话解释什么是机器学习。"}],
    [{"role": "user", "content": "Python 中 list 和 tuple 的区别是什么？"}],
    [{"role": "user", "content": "解释一下 RESTful API 的设计原则。"}],
]


def post_chat(api_key: str | None, messages: list[dict], stream: bool = False):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": MODEL_NAME,
        "messages": messages,
        "max_tokens": 128,
        "temperature": 0.2,
        "stream": stream,
    }
    if stream:
        payload["stream_options"] = {"include_usage": True}

    response = requests.post(
        f"{VLLM_BASE_URL}/v1/chat/completions",
        headers=headers,
        json=payload,
        stream=stream,
        timeout=60,
    )
    return response


def consume_stream(response: requests.Response) -> dict:
    text_parts: list[str] = []
    usage = None
    for raw_line in response.iter_lines():
        if not raw_line:
            continue
        line = raw_line.decode("utf-8")
        if not line.startswith("data: "):
            continue
        payload = line[6:]
        if payload == "[DONE]":
            break
        chunk = json.loads(payload)
        for choice in chunk.get("choices", []):
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if content:
                text_parts.append(content)
        if chunk.get("usage"):
            usage = chunk["usage"]
    return {"content": "".join(text_parts), "usage": usage}


def print_usage(label: str, usage: dict | None):
    if not usage:
        print(f"{label}: no usage returned")
        return
    details = usage.get("prompt_tokens_details") or {}
    print(
        f"{label}: prompt={usage.get('prompt_tokens')} "
        f"completion={usage.get('completion_tokens')} "
        f"total={usage.get('total_tokens')} "
        f"cached={details.get('cached_tokens', 0) or 0}"
    )


def main():
    print("== health check ==")
    try:
        resp = requests.get(f"{VLLM_BASE_URL}/health", timeout=10)
        resp.raise_for_status()
        print(resp.status_code)
    except requests.exceptions.RequestException as exc:
        print(f"无法连接 vLLM 服务: {exc}")
        print(f"当前测试地址: {VLLM_BASE_URL}")
        print("请先确认以下两点:")
        print("1. 已经启动 .\\start_vllm.ps1")
        print("2. 服务实际监听端口和 VLLM_BASE_URL 一致")
        return

    print("\n== auth check ==")
    try:
        models_unauth = requests.get(f"{VLLM_BASE_URL}/v1/models", timeout=10)
        print(f"/v1/models without key -> {models_unauth.status_code}")
    except requests.exceptions.RequestException as exc:
        print(f"/v1/models auth check failed: {exc}")

    unauth = post_chat(None, TEST_MESSAGES[0], stream=False)
    print(f"missing key -> {unauth.status_code}")
    if unauth.status_code != 401:
        print(unauth.text)

    print("\n== non-stream tracking ==")
    for index, (name, api_key) in enumerate(API_KEYS.items()):
        resp = post_chat(api_key, TEST_MESSAGES[index % len(TEST_MESSAGES)], stream=False)
        resp.raise_for_status()
        data = resp.json()
        print(f"{name}: {data['choices'][0]['message']['content'][:60]}")
        print_usage(name, data.get("usage"))
        time.sleep(0.2)

    print("\n== repeated prompt for cache hit ==")
    repeated = TEST_MESSAGES[0]
    for name, api_key in API_KEYS.items():
        resp = post_chat(api_key, repeated, stream=False)
        resp.raise_for_status()
        print_usage(f"{name} repeat", resp.json().get("usage"))
        time.sleep(0.2)

    print("\n== streaming tracking ==")
    stream_resp = post_chat(API_KEYS["admin"], TEST_MESSAGES[1], stream=True)
    stream_resp.raise_for_status()
    stream_data = consume_stream(stream_resp)
    print(stream_data["content"][:80])
    print_usage("stream", stream_data["usage"])

    print("\n== admin api ==")
    try:
        admin_health = requests.get(f"{ADMIN_BASE_URL}/api/health", timeout=10)
        print(admin_health.json())
        overview = requests.get(f"{ADMIN_BASE_URL}/api/stats/overview?days=7", timeout=10)
        print(json.dumps(overview.json(), ensure_ascii=False, indent=2))
    except requests.exceptions.RequestException as exc:
        print(f"管理 API 不可用: {exc}")
        print(f"当前管理 API 地址: {ADMIN_BASE_URL}")


if __name__ == "__main__":
    main()
