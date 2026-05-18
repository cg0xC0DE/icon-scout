"""
IconScout Service - 系统配置
"""

import os

# ============================================================
# 服务配置
# ============================================================
SERVICE_HOST = "0.0.0.0"
SERVICE_PORT = 55123
DEBUG_MODE = True

# ============================================================
# 存储配置
# ============================================================
LOCAL_STORAGE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "icons")
LOCAL_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "icon_db.json")
TASK_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "tasks.json")

# Azure Blob Storage 容器名
AZURE_CONTAINER_NAME = "iconscout"
AZURE_ICON_PREFIX = "icons/"

# ============================================================
# 爬虫配置
# ============================================================
SCRAPER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
SCRAPER_TIMEOUT = 15  # 秒
SCRAPER_MAX_RETRIES = 3
SCRAPER_THREAD_POOL_SIZE = 4

# GitHub API Token（认证后限速 5000 次/小时，未认证仅 60 次）
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")

# ============================================================
# 图标搜索策略
# ============================================================
# 优先级从高到低
ICON_SEARCH_STRATEGIES = [
    "official_website_meta",      # 官网 meta/link 标签
    "official_website_manifest",  # Web App Manifest
    "favicon_fallback",           # /favicon.ico 直接访问
    "google_favicon_api",         # Google Favicon API
    "clearbit_logo_api",          # Clearbit Logo API
    "duckduckgo_icon_api",        # DuckDuckGo Instant Answer API
    "github_org_avatar",          # GitHub 组织头像
    "web_search_icon",            # 全网搜索图标
]

# ============================================================
# 颜色分析配置
# ============================================================
COLOR_CLUSTER_COUNT = 5          # 提取主色数量
COLOR_SAMPLE_SIZE = 1000         # 采样像素数
COLOR_MIN_PERCENTAGE = 5         # 最小占比百分比（低于此值忽略）

# ============================================================
# 前端配置
# ============================================================
FRONTEND_PORT = 55124
CORS_ORIGINS = ["*"]

# ============================================================
# 已知品牌域名映射（加速查找，LLM 兜底未收录品牌）
# ============================================================
KNOWN_BRANDS = {
    "openai": {"domain": "openai.com", "aliases": ["chatgpt", "gpt"]},
    "anthropic": {"domain": "anthropic.com", "aliases": ["claude"]},
    "google": {"domain": "google.com", "aliases": ["gemini", "deepmind", "google ai"]},
    "meta": {"domain": "ai.meta.com", "aliases": ["llama", "meta ai"]},
    "mistral": {"domain": "mistral.ai", "aliases": ["mistral ai"]},
    "cohere": {"domain": "cohere.com", "aliases": []},
    "stability": {"domain": "stability.ai", "aliases": ["stable diffusion", "stability ai"]},
    "midjourney": {"domain": "midjourney.com", "aliases": []},
    "huggingface": {"domain": "huggingface.co", "aliases": ["hf", "hugging face"]},
    "baidu": {"domain": "yiyan.baidu.com", "aliases": ["文心一言", "ernie", "wenxin"]},
    "alibaba": {"domain": "tongyi.aliyun.com", "aliases": ["通义千问", "qwen", "tongyi"]},
    "zhipu": {"domain": "zhipuai.cn", "aliases": ["智谱", "glm", "chatglm"]},
    "moonshot": {"domain": "moonshot.cn", "aliases": ["月之暗面", "kimi"]},
    "minimax": {"domain": "minimaxi.com", "aliases": ["minimax"]},
    "baichuan": {"domain": "baichuan-ai.com", "aliases": ["百川"]},
    "deepseek": {"domain": "deepseek.com", "aliases": ["深度求索"]},
    "xai": {"domain": "x.ai", "aliases": ["grok"]},
    "perplexity": {"domain": "perplexity.ai", "aliases": []},
    "runway": {"domain": "runwayml.com", "aliases": ["runway ml"]},
    "pika": {"domain": "pika.art", "aliases": []},
    "suno": {"domain": "suno.ai", "aliases": []},
    "elevenlabs": {"domain": "elevenlabs.io", "aliases": ["eleven labs"]},
    "replicate": {"domain": "replicate.com", "aliases": []},
    "together": {"domain": "together.ai", "aliases": ["together ai"]},
    "groq": {"domain": "groq.com", "aliases": []},
    "cursor": {"domain": "cursor.com", "aliases": []},
    "windsurf": {"domain": "windsurf.com", "aliases": ["codeium"]},
    # --- 社交 / 内容 ---
    "微信": {"domain": "weixin.qq.com", "aliases": ["wechat"]},
    "抖音": {"domain": "douyin.com", "aliases": ["tiktok"]},
    "bilibili": {"domain": "bilibili.com", "aliases": ["b站", "哔哩哔哩"]},
    "小红书": {"domain": "xiaohongshu.com", "aliases": ["red"]},
    "小宇宙": {"domain": "xiaoyuzhoufm.com", "aliases": ["小宇宙播客", "xiaoyuzhou"]},
    "spotify": {"domain": "spotify.com", "aliases": []},
    "youtube": {"domain": "youtube.com", "aliases": []},
    "twitter": {"domain": "x.com", "aliases": ["x", "推特"]},
    "instagram": {"domain": "instagram.com", "aliases": ["ins"]},
    "discord": {"domain": "discord.com", "aliases": []},
    "telegram": {"domain": "telegram.org", "aliases": ["tg", "电报"]},
    "slack": {"domain": "slack.com", "aliases": []},
    "notion": {"domain": "notion.so", "aliases": []},
    "figma": {"domain": "figma.com", "aliases": []},
    # --- 消费品牌 ---
    "nike": {"domain": "nike.com", "aliases": ["耐克"]},
    "adidas": {"domain": "adidas.com", "aliases": ["阿迪达斯"]},
    "apple": {"domain": "apple.com", "aliases": ["苹果"]},
    "starbucks": {"domain": "starbucks.com", "aliases": ["星巴克"]},
    "coca-cola": {"domain": "coca-cola.com", "aliases": ["可口可乐", "coke"]},
    # --- 中国互联网 ---
    "得到": {"domain": "dedao.cn", "aliases": ["得到app", "dedao"]},
    "飞书": {"domain": "feishu.cn", "aliases": ["lark"]},
    "钉钉": {"domain": "dingtalk.com", "aliases": ["dingtalk"]},
    "美团": {"domain": "meituan.com", "aliases": []},
    "拼多多": {"domain": "pinduoduo.com", "aliases": ["pdd"]},
}

# ============================================================
# LLM 配置（用于辅助域名解析、图标排序、品牌配色知识）
# ============================================================
LLM_PROVIDERS = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "supports_vision": False,
    },
    "minimax": {
        "base_url": "https://api.minimax.io/v1",
        "model": "MiniMax-M2.1",
        "supports_vision": False,
    },
}
# 默认使用的 LLM provider
LLM_DEFAULT_PROVIDER = "deepseek"
LLM_TIMEOUT = 30
LLM_MAX_TOKENS = 1024
