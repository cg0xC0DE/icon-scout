"""
IconScout Service - LLM 辅助模块
使用 DeepSeek / MiniMax 等兼容 OpenAI 格式的 LLM 来：
1. 辅助域名解析（当 KNOWN_VENDORS 没有匹配时）
2. 图标排序（根据元数据判断哪些最可能是官方 logo）
3. 品牌配色知识（补充配色分析）
"""

import json
import logging
from openai import OpenAI

from icon_module.config import (
    LLM_PROVIDERS,
    LLM_DEFAULT_PROVIDER,
    LLM_TIMEOUT,
    LLM_MAX_TOKENS,
)

logger = logging.getLogger(__name__)

# ============================================================
# LLM 客户端（懒加载）
# ============================================================
_clients: dict[str, OpenAI | None] = {}


def _get_client(provider: str = None) -> tuple[OpenAI | None, dict]:
    """获取 LLM 客户端，返回 (client, provider_config) 或 (None, {})"""
    provider = provider or LLM_DEFAULT_PROVIDER
    if provider in _clients:
        return _clients[provider], LLM_PROVIDERS.get(provider, {})

    config = LLM_PROVIDERS.get(provider)
    if not config:
        logger.warning(f"未知的 LLM provider: {provider}")
        _clients[provider] = None
        return None, {}

    try:
        # 从 credentials 获取 API key
        from icon_module.credentials import DEEPSEEK_API_KEY, MINIMAX_API_KEY
        key_map = {
            "deepseek": DEEPSEEK_API_KEY,
            "minimax": MINIMAX_API_KEY,
        }
        api_key = key_map.get(provider, "")
        if not api_key:
            logger.warning(f"LLM provider {provider} 的 API Key 未配置")
            _clients[provider] = None
            return None, config

        client = OpenAI(
            api_key=api_key,
            base_url=config["base_url"],
            timeout=LLM_TIMEOUT,
        )
        _clients[provider] = client
        logger.info(f"LLM 客户端已初始化: {provider} ({config['base_url']})")
        return client, config
    except Exception as e:
        logger.warning(f"LLM 客户端初始化失败 ({provider}): {e}")
        _clients[provider] = None
        return None, config


def _try_providers(fn):
    """尝试所有可用的 provider，直到一个成功"""
    for provider in LLM_PROVIDERS:
        client, config = _get_client(provider)
        if client:
            try:
                return fn(client, config)
            except Exception as e:
                logger.warning(f"LLM 调用失败 ({provider}): {e}")
                continue
    return None


def _chat(client: OpenAI, config: dict, system: str, user: str) -> str | None:
    """发送一次 chat 请求，返回文本内容"""
    try:
        resp = client.chat.completions.create(
            model=config["model"],
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=LLM_MAX_TOKENS,
            temperature=0.1,
        )
        content = resp.choices[0].message.content
        # MiniMax M2 系列可能包含 <think> 标签，去掉
        if content and "<think>" in content:
            import re
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        return content
    except Exception as e:
        logger.warning(f"LLM chat 失败: {e}")
        return None


# ============================================================
# 功能 1: 辅助域名解析
# ============================================================
def llm_resolve_domain(vendor_name: str) -> str | None:
    """
    让 LLM 告诉我们某个品牌/厂商的官方网站域名。
    返回域名字符串（如 "google.com"）或 None。
    """
    system = (
        "你是一个品牌信息专家。用户会给你一个公司/品牌/产品名称，"
        "你需要返回它的官方网站主域名。"
        "只返回域名本身，不要加 https:// 或路径。"
        "如果不确定，返回 null。"
        "返回格式为纯 JSON: {\"domain\": \"example.com\"} 或 {\"domain\": null}"
    )
    user = f"品牌名称: {vendor_name}"

    def _call(client, config):
        result = _chat(client, config, system, user)
        if result:
            try:
                data = json.loads(result.strip().strip("```json").strip("```").strip())
                domain = data.get("domain")
                if domain and isinstance(domain, str) and "." in domain:
                    logger.info(f"LLM 域名解析: {vendor_name} -> {domain}")
                    return domain
            except (json.JSONDecodeError, AttributeError):
                # 尝试直接提取域名
                import re
                match = re.search(r'[\w.-]+\.\w{2,}', result)
                if match:
                    return match.group(0)
        return None

    return _try_providers(_call)


# ============================================================
# 功能 2: 图标排序 & 过滤
# ============================================================
def llm_rank_icons(vendor_name: str, icons_metadata: list[dict]) -> list[int]:
    """
    让 LLM 根据图标元数据判断哪些最可能是官方 logo。
    icons_metadata: [{"index": 0, "source": "meta_link", "sizes": "32x32",
                       "width": 32, "height": 32, "format": "png",
                       "url_path": "/favicon-32x32.png", "aspect_ratio": 1.0}, ...]
    返回排序后的 index 列表（最可能是 logo 的在前），或空列表表示失败。
    """
    if not icons_metadata:
        return []

    system = (
        "你是一个品牌图标识别专家。用户会给你一个品牌名称和一组候选图标的元数据。\n"
        "你需要判断哪些最可能是该品牌的官方 logo/icon，哪些不是（如社交分享横幅图、其他品牌的图标等）。\n\n"
        "判断依据：\n"
        "- 官方 logo 通常是正方形或接近正方形的\n"
        "- 来源为 meta_link、manifest、favicon 的通常比 web_search 更可靠\n"
        "- OG image (meta_og:image) 通常是社交分享横幅，不是 logo\n"
        "- 宽高比远离 1:1 的图片（如 1200x630）很可能是横幅而非 logo\n"
        "- URL 路径中包含 'logo'、'icon'、'favicon' 的更可能是 logo\n"
        "- 来自 Google Favicon API、Clearbit、DuckDuckGo 的通常是正确的 favicon\n"
        "- GitHub 头像通常是正确的品牌标识\n\n"
        "返回格式为纯 JSON:\n"
        "{\"ranked_indices\": [2, 0, 3], \"rejected_indices\": [1, 4], \"reason\": \"简要说明\"}\n"
        "ranked_indices: 按可信度从高到低排列的图标 index\n"
        "rejected_indices: 明确不是该品牌 logo 的图标 index"
    )

    # 简化元数据，避免 token 过多
    simplified = []
    for m in icons_metadata:
        simplified.append({
            "index": m["index"],
            "source": m["source"],
            "size": f"{m.get('width', 0)}x{m.get('height', 0)}",
            "format": m.get("format", "?"),
            "url_hint": m.get("url_path", "")[-60:],  # URL 尾部
            "aspect": round(m.get("aspect_ratio", 1.0), 2),
        })

    user = f"品牌: {vendor_name}\n候选图标:\n{json.dumps(simplified, ensure_ascii=False, indent=1)}"

    def _call(client, config):
        result = _chat(client, config, system, user)
        if result:
            try:
                data = json.loads(result.strip().strip("```json").strip("```").strip())
                ranked = data.get("ranked_indices", [])
                rejected = set(data.get("rejected_indices", []))
                logger.info(f"LLM 图标排序: ranked={ranked}, rejected={list(rejected)}, reason={data.get('reason', '')}")
                # 返回排序后的 index（排除被拒绝的）
                return [i for i in ranked if i not in rejected]
            except (json.JSONDecodeError, AttributeError) as e:
                logger.warning(f"LLM 图标排序解析失败: {e}")
        return []

    result = _try_providers(_call)
    return result if result else []


# ============================================================
# 功能 3: 品牌配色知识
# ============================================================
def llm_brand_colors(vendor_name: str) -> list[dict]:
    """
    让 LLM 告诉我们某个品牌的官方配色方案。
    返回颜色列表 [{"hex": "#4285F4", "name": "Google Blue", "usage": "主色"}, ...] 或空列表。
    """
    system = (
        "你是一个品牌设计专家。用户会给你一个品牌名称，"
        "你需要返回该品牌的官方配色方案（品牌色）。\n"
        "返回格式为纯 JSON 数组:\n"
        "[{\"hex\": \"#4285F4\", \"name\": \"Google Blue\", \"usage\": \"主色\"},\n"
        " {\"hex\": \"#EA4335\", \"name\": \"Google Red\", \"usage\": \"辅助色\"}]\n"
        "如果不确定，返回空数组 []。\n"
        "只返回你确信的官方品牌色，不要猜测。hex 必须是标准 6 位格式。"
    )
    user = f"品牌: {vendor_name}"

    def _call(client, config):
        result = _chat(client, config, system, user)
        if result:
            try:
                # 尝试解析 JSON
                cleaned = result.strip().strip("```json").strip("```").strip()
                data = json.loads(cleaned)
                if isinstance(data, list):
                    # 验证格式
                    valid = []
                    for item in data:
                        if isinstance(item, dict) and "hex" in item:
                            hex_val = item["hex"].strip()
                            if len(hex_val) == 7 and hex_val.startswith("#"):
                                valid.append({
                                    "hex": hex_val.upper(),
                                    "name": item.get("name", ""),
                                    "usage": item.get("usage", ""),
                                })
                    if valid:
                        logger.info(f"LLM 品牌配色: {vendor_name} -> {len(valid)} 种颜色")
                    return valid
            except (json.JSONDecodeError, AttributeError) as e:
                logger.warning(f"LLM 品牌配色解析失败: {e}")
        return []

    result = _try_providers(_call)
    return result if result else []


# ============================================================
# 功能 4: 配色审查（LLM 校验提取的颜色是否正确）
# ============================================================
def llm_review_colors(vendor_name: str, extracted_colors: list[dict], brand_colors: list[dict]) -> dict:
    """
    让 LLM 审查从图标中提取的配色是否正确。
    extracted_colors: [{"hex": "#F8F8F8", "name": "White", "percentage": 68.1}, ...]
    brand_colors: [{"hex": "#4285F4", "name": "Google Blue", "usage": "主色"}, ...]
    返回: {
        "verdict": "incorrect" | "partial" | "correct",
        "reason": "...",
        "corrected_colors": [{"hex": "#4285F4", "name": "Google Blue", "role": "主色", "source": "brand"}, ...]
    }
    """
    system = (
        "你是一个品牌配色审查专家。用户会给你一个品牌名称、从图标像素中提取的颜色、以及已知的品牌官方色。\n"
        "你需要审查提取的颜色是否能代表该品牌的配色方案。\n\n"
        "常见问题：\n"
        "- 提取色以白色/灰色/黑色（背景色）为主，真正的品牌色占比很低\n"
        "- 提取色来自低分辨率图标，颜色不准确\n"
        "- 提取色缺少品牌的关键颜色\n\n"
        "你需要输出一个最终的、正确的品牌配色方案，综合品牌官方色和提取色。\n"
        "规则：\n"
        "- 品牌官方色优先级最高\n"
        "- 去掉纯白(#FFFFFF/#F8F8F8等)、纯黑(#000000/#080808等)、纯灰等背景色\n"
        "- 保留真正代表品牌的颜色\n"
        "- 每个颜色标注 role（主色/辅助色/强调色/背景色）\n\n"
        "返回格式为纯 JSON:\n"
        "{\n"
        "  \"verdict\": \"incorrect\",\n"
        "  \"reason\": \"提取色以白色背景为主，缺少品牌核心色\",\n"
        "  \"final_palette\": [\n"
        "    {\"hex\": \"#4285F4\", \"name\": \"Google Blue\", \"role\": \"主色\"},\n"
        "    {\"hex\": \"#EA4335\", \"name\": \"Google Red\", \"role\": \"辅助色\"}\n"
        "  ]\n"
        "}"
    )

    extracted_summary = [{"hex": c.get("hex", ""), "name": c.get("name", ""), "pct": c.get("percentage", 0)} for c in extracted_colors]
    brand_summary = [{"hex": c.get("hex", ""), "name": c.get("name", "")} for c in brand_colors]

    user = (
        f"品牌: {vendor_name}\n"
        f"图标提取色: {json.dumps(extracted_summary, ensure_ascii=False)}\n"
        f"已知品牌色: {json.dumps(brand_summary, ensure_ascii=False) if brand_summary else '无'}"
    )

    def _call(client, config):
        result = _chat(client, config, system, user)
        if result:
            try:
                cleaned = result.strip().strip("```json").strip("```").strip()
                data = json.loads(cleaned)
                verdict = data.get("verdict", "unknown")
                reason = data.get("reason", "")
                palette = []
                for item in data.get("final_palette", []):
                    if isinstance(item, dict) and "hex" in item:
                        hex_val = item["hex"].strip()
                        if len(hex_val) == 7 and hex_val.startswith("#"):
                            palette.append({
                                "hex": hex_val.upper(),
                                "name": item.get("name", ""),
                                "role": item.get("role", ""),
                            })
                logger.info(f"LLM 配色审查: {vendor_name} -> {verdict}, {len(palette)} 色, {reason}")
                return {"verdict": verdict, "reason": reason, "final_palette": palette}
            except (json.JSONDecodeError, AttributeError) as e:
                logger.warning(f"LLM 配色审查解析失败: {e}")
        return None

    result = _try_providers(_call)
    return result if result else {"verdict": "unknown", "reason": "LLM 不可用", "final_palette": []}


# ============================================================
# 检查 LLM 是否可用
# ============================================================
def is_llm_available() -> bool:
    """检查是否有任何 LLM provider 可用"""
    for provider in LLM_PROVIDERS:
        client, _ = _get_client(provider)
        if client:
            return True
    return False
