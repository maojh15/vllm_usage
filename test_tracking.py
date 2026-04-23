#!/usr/bin/env python3
"""
测试脚本 - 验证 Token 使用量统计功能

用法:
  1. 先启动 vLLM 服务（带 middleware）
  2. 运行此脚本发送测试请求
  3. 查看统计报告
"""

import json
import requests
import time
import sys

# ==================== 配置 ====================
VLLM_BASE_URL = "http://localhost:8000"
ADMIN_BASE_URL = "http://localhost:8080"

# 测试用的 API Keys（对应 api_keys.json）
API_KEYS = {
    "用户A": "sk-user-001",
    "用户B": "sk-user-002",
    "用户C": "sk-user-003",
}

# 测试 prompts
TEST_PROMPTS = [
    {"role": "user", "content": "请用一句话解释什么是机器学习。"},
    {"role": "user", "content": "Python 中 list 和 tuple 的区别是什么？"},
    {"role": "user", "content": "写一个计算斐波那契数列的 Python 函数。"},
    {"role": "user", "content": "解释一下 RESTful API 的设计原则。"},
    {"role": "user", "content": "什么是微服务架构？它有哪些优缺点？"},
]


def test_chat_completion(api_key: str, messages: list, stream: bool = False):
    """测试 Chat Completion API"""
    url = f"{VLLM_BASE_URL}/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 256,
        "stream": stream,
    }

    try:
        response = requests.post(url, json=payload, headers=headers, stream=stream)
        response.raise_for_status()

        if stream:
            # 流式响应
            output = ""
            usage = None
            for line in response.iter_lines():
                if line:
                    line_str = line.decode("utf-8")
                    if line_str.startswith("data: "):
                        data = line_str[6:]
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                            if chunk.get("choices"):
                                content = chunk["choices"][0].get("delta", {}).get("content", "")
                                output += content
                            if chunk.get("usage"):
                                usage = chunk["usage"]
                        except json.JSONDecodeError:
                            pass
            return {"content": output[:100], "usage": usage}
        else:
            # 非流式响应
            data = response.json()
            content = data["choices"][0]["message"]["content"][:100]
            usage = data.get("usage", {})
            return {"content": content, "usage": usage}

    except requests.exceptions.RequestException as e:
        return {"error": str(e)}


def test_admin_api():
    """测试管理 API"""
    print("\n" + "=" * 60)
    print("📊 查询管理 API")
    print("=" * 60)

    # 1. 健康检查
    try:
        resp = requests.get(f"{ADMIN_BASE_URL}/api/health")
        print(f"\n✅ 健康检查: {resp.json()}")
    except Exception as e:
        print(f"\n❌ 健康检查失败: {e}")

    # 2. 概览统计
    try:
        resp = requests.get(f"{ADMIN_BASE_URL}/api/stats/overview?days=7")
        data = resp.json()
        print(f"\n📈 使用概览:")
        print(f"   用户数: {data['user_count']}")
        for user in data["users"]:
            print(f"   - {user['user_id']}: {user['total_tokens']} tokens "
                  f"(缓存命中: {user['total_cached_tokens']}, "
                  f"命中率: {user['cache_hit_rate']}%)")
    except Exception as e:
        print(f"\n❌ 概览查询失败: {e}")

    # 3. 单个用户统计
    for name, api_key in API_KEYS.items():
        user_id = api_key.replace("sk-", "user_")
        try:
            resp = requests.get(f"{ADMIN_BASE_URL}/api/users/{user_id}/stats?days=7")
            if resp.status_code == 200:
                stats = resp.json()
                print(f"\n👤 {name} ({user_id}):")
                print(f"   请求数: {stats['request_count']}")
                print(f"   输入 tokens: {stats['total_prompt_tokens']}")
                print(f"   输出 tokens: {stats['total_completion_tokens']}")
                print(f"   缓存命中: {stats['total_cached_tokens']} "
                      f"(命中率: {stats['cache_hit_rate']}%)")
                print(f"   平均延迟: {stats['avg_latency_ms']:.0f}ms")
        except Exception as e:
            print(f"\n❌ {name} 统计查询失败: {e}")

    # 4. 使用记录
    try:
        resp = requests.get(f"{ADMIN_BASE_URL}/api/records?limit=5")
        data = resp.json()
        print(f"\n📝 最近 {data['total_records']} 条记录:")
        for record in data["records"]:
            print(f"   - {record['user_id']}: {record['prompt_tokens']}→{record['completion_tokens']} "
                  f"(cached: {record['cached_tokens']})")
    except Exception as e:
        print(f"\n❌ 记录查询失败: {e}")


def main():
    print("=" * 60)
    print("🧪 vLLM Token 使用量统计 - 测试脚本")
    print("=" * 60)

    # 检查服务是否可用
    try:
        resp = requests.get(f"{VLLM_BASE_URL}/v1/models", timeout=3)
        if resp.status_code == 200:
            models = resp.json()["data"]
            print(f"\n✅ vLLM 服务可用，模型: {[m['id'] for m in models]}")
        else:
            print(f"\n❌ vLLM 服务返回 {resp.status_code}")
            return
    except requests.exceptions.RequestException as e:
        print(f"\n❌ 无法连接 vLLM 服务: {e}")
        print("   请先启动 vLLM 服务:")
        print("   ./start_vllm.sh 或 .\\start_vllm.ps1")
        return

    # 发送测试请求
    print("\n" + "-" * 60)
    print("📤 发送测试请求")
    print("-" * 60)

    for i, (name, api_key) in enumerate(API_KEYS.items()):
        prompt = TEST_PROMPTS[i % len(TEST_PROMPTS)]
        print(f"\n👤 {name} 发送请求...")
        result = test_chat_completion(api_key, [prompt])

        if "error" in result:
            print(f"   ❌ 错误: {result['error']}")
        else:
            usage = result.get("usage", {})
            cached = usage.get("prompt_tokens_details", {}).get("cached_tokens", 0) or 0
            print(f"   ✅ 回复: {result['content']}...")
            print(f"   📊 Token: 输入={usage.get('prompt_tokens', '?')}, "
                  f"输出={usage.get('completion_tokens', '?')}, "
                  f"缓存={cached}")

        time.sleep(0.5)  # 间隔避免请求太快

    # 再发送一些请求来测试缓存命中
    print("\n" + "-" * 60)
    print("🔄 发送重复请求（测试 Prefix Cache 命中）")
    print("-" * 60)

    repeated_prompt = [{"role": "user", "content": "请用一句话解释什么是机器学习。"}]
    for name, api_key in API_KEYS.items():
        print(f"\n👤 {name} 发送重复请求...")
        result = test_chat_completion(api_key, repeated_prompt)

        if "error" not in result:
            usage = result.get("usage", {})
            cached = usage.get("prompt_tokens_details", {}).get("cached_tokens", 0) or 0
            cache_status = "🟢 缓存命中" if cached > 0 else "🔴 未命中"
            print(f"   {cache_status}: cached_tokens={cached}")

    # 查询管理 API
    test_admin_api()

    print("\n" + "=" * 60)
    print("✅ 测试完成！")
    print("=" * 60)
    print("\n💡 提示:")
    print(f"   - 数据库文件: token_usage.db")
    print(f"   - 管理 API 文档: {ADMIN_BASE_URL}/docs")
    print(f"   - 查看完整报告: curl {ADMIN_BASE_URL}/api/report")


if __name__ == "__main__":
    main()
