"""
IconScout - LLM 连通性测试
运行: python test_llm.py
确保 credentials.py 中已填入 API Key
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from icon_module.llm_helper import _get_client, _chat, is_llm_available
from icon_module.config import LLM_PROVIDERS

print("=" * 50)
print("IconScout LLM 连通性测试")
print("=" * 50)

for provider, config in LLM_PROVIDERS.items():
    print(f"\n--- 测试 {provider} ---")
    print(f"  base_url: {config['base_url']}")
    print(f"  model:    {config['model']}")

    client, cfg = _get_client(provider)
    if not client:
        print(f"  ❌ 客户端初始化失败（API Key 未配置或为空）")
        continue

    print(f"  ✅ 客户端已初始化")

    # 简单测试
    result = _chat(client, cfg, "你是一个助手。", "请回复 OK")
    if result:
        print(f"  ✅ 文本对话正常: {result[:50]}")
    else:
        print(f"  ❌ 文本对话失败")
        continue

    # 测试域名解析
    from icon_module.llm_helper import llm_resolve_domain
    domain = llm_resolve_domain("Google")
    print(f"  域名解析测试 (Google): {domain or '失败'}")

    # 测试品牌配色
    from icon_module.llm_helper import llm_brand_colors
    colors = llm_brand_colors("Google")
    if colors:
        print(f"  品牌配色测试 (Google): {len(colors)} 种颜色")
        for c in colors:
            print(f"    {c['hex']} - {c.get('name', '')} ({c.get('usage', '')})")
    else:
        print(f"  品牌配色测试: 未返回结果")

print("\n" + "=" * 50)
print(f"LLM 可用: {is_llm_available()}")
print("=" * 50)
