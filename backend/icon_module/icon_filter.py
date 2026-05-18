"""
IconScout Service - 图标质量过滤器
启发式规则 + LLM 辅助，过滤非 logo 图片、排序、去重。
"""

import io
import hashlib
import logging
from urllib.parse import urlparse

from PIL import Image

logger = logging.getLogger(__name__)


# ============================================================
# 启发式规则过滤
# ============================================================
def heuristic_filter(icons: list[dict]) -> list[dict]:
    """
    对下载后的图标列表进行启发式过滤和标注。
    每个 icon dict 需要有: url, source, width, height, format, image_bytes
    返回过滤后的列表，每个 icon 增加:
      - aspect_ratio: 宽高比
      - is_banner: 是否为横幅图
      - is_logo_likely: 是否可能是 logo
      - quality_score: 质量分数 (0-100)
    """
    for icon in icons:
        w = icon.get("width", 0)
        h = icon.get("height", 0)
        source = icon.get("source", "")
        url = icon.get("url", "")
        fmt = icon.get("format", "")
        url_lower = url.lower()
        url_path = urlparse(url).path.lower()

        # 宽高比
        if w > 0 and h > 0:
            aspect = w / h
        else:
            aspect = 1.0
        icon["aspect_ratio"] = aspect

        # 是否为横幅图（宽高比 > 1.8 或 < 0.55）
        is_banner = aspect > 1.8 or aspect < 0.55
        icon["is_banner"] = is_banner

        # 质量评分
        score = 50  # 基础分

        # === 来源加分/减分 ===
        if source in ("meta_link", "manifest"):
            score += 15
        elif source in ("favicon_fallback",):
            score += 10
        elif source in ("google_favicon_api", "clearbit_logo_api", "duckduckgo_icon_api"):
            score += 12
        elif source in ("github_org_avatar", "github_user_avatar"):
            score += 18
        elif source == "app_store":
            score += 20
        elif source == "page_img_logo":
            score += 14
        elif source == "github_repo_logo":
            score += 22
        elif source == "simple_icons":
            score += 15
        elif source == "logo_dev":
            score += 16
        elif source == "web_search":
            score -= 5

        # OG image / twitter image 大幅减分
        if "og:image" in source or "twitter:image" in source:
            score -= 30
        if source.startswith("meta_og") or source.startswith("meta_twitter"):
            score -= 30

        # === 横幅图减分 ===
        if is_banner:
            score -= 25

        # === URL 路径加分 ===
        if any(kw in url_path for kw in ["logo", "icon", "favicon", "brand", "mark"]):
            score += 10
        if any(kw in url_path for kw in ["og-image", "share", "social", "banner", "preview", "card"]):
            score -= 20

        # === 尺寸加分 ===
        url_has_logo_kw = any(kw in url_path for kw in ["logo", "brand", "mark"])
        # 正方形或接近正方形加分
        if 0.8 <= aspect <= 1.25:
            score += 10
        # 合理的 icon 尺寸 (16-512)
        if w > 0 and 16 <= w <= 512 and 16 <= h <= 512:
            score += 5
        # 大图：如果 URL 含 logo 关键词则加分（高分辨率 logo），否则减分（可能是照片/横幅）
        if w > 1000 or h > 1000:
            if url_has_logo_kw:
                score += 5  # 高分辨率 logo 加分
            else:
                score -= 10
        # 高分辨率正方形 logo 额外加分（>=256px）
        if w >= 256 and h >= 256 and 0.8 <= aspect <= 1.25 and url_has_logo_kw:
            score += 8
        # 非常小的图标（<16px）
        if 0 < w < 16 or 0 < h < 16:
            score -= 10

        # === 格式加分 ===
        if fmt == "svg":
            score += 8  # SVG 通常是高质量 logo
        elif fmt == "ico":
            score += 3

        icon["quality_score"] = max(0, min(100, score))
        icon["is_logo_likely"] = score >= 40 and not is_banner

    return icons


def filter_and_sort(icons: list[dict], min_score: int = 25) -> list[dict]:
    """
    过滤低质量图标，按质量分数排序。
    """
    # 先标注
    icons = heuristic_filter(icons)

    # 过滤
    filtered = [i for i in icons if i["quality_score"] >= min_score]

    # 去重（基于图片内容 hash）
    filtered = deduplicate_by_hash(filtered)

    # 排序：质量分数 > 尺寸
    filtered.sort(key=lambda x: (
        x["quality_score"],
        x["width"] * x["height"] if x["width"] > 0 else 0,
    ), reverse=True)

    return filtered


def deduplicate_by_hash(icons: list[dict]) -> list[dict]:
    """
    基于图片内容 hash 去重。保留质量分数最高的。
    """
    hash_map: dict[str, dict] = {}
    for icon in icons:
        img_bytes = icon.get("image_bytes", b"")
        if not img_bytes:
            continue

        # 缩略图 hash（避免不同尺寸的同一图标被认为不同）
        content_hash = _perceptual_hash(img_bytes)
        if content_hash in hash_map:
            existing = hash_map[content_hash]
            new_pixels = icon.get("width", 0) * icon.get("height", 0)
            old_pixels = existing.get("width", 0) * existing.get("height", 0)
            new_score = icon.get("quality_score", 0)
            old_score = existing.get("quality_score", 0)
            # 优先保留更大尺寸的图片（当分数差距不超过 20）或分数明显更高的
            if new_score > old_score + 20:
                hash_map[content_hash] = icon
            elif old_score > new_score + 20:
                pass  # 保留旧的
            elif new_pixels > old_pixels:
                hash_map[content_hash] = icon
        else:
            hash_map[content_hash] = icon

    return list(hash_map.values())


def _perceptual_hash(img_bytes: bytes, size: int = 8) -> str:
    """
    简单的感知哈希：缩小到 8x8 灰度，比较平均值。
    相同图标不同尺寸会得到相同/相近的 hash。
    """
    try:
        img = Image.open(io.BytesIO(img_bytes)).convert("L").resize((size, size), Image.LANCZOS)
        pixels = list(img.getdata())
        avg = sum(pixels) / len(pixels)
        bits = "".join("1" if p > avg else "0" for p in pixels)
        return hashlib.md5(bits.encode()).hexdigest()[:12]
    except Exception:
        # 无法处理的图片（SVG 等），用内容 hash
        return hashlib.md5(img_bytes[:2048]).hexdigest()[:12]


def pick_best_for_color_analysis(icons: list[dict]) -> bytes | None:
    """
    选择最适合做配色分析的图标。
    优先选择：高质量分数 + 正方形 + 合理尺寸 + 非 SVG。
    """
    candidates = []
    for icon in icons:
        if icon.get("format") == "svg":
            continue
        if not icon.get("image_bytes"):
            continue
        if icon.get("is_banner"):
            continue

        score = icon.get("quality_score", 0)
        w = icon.get("width", 0)
        h = icon.get("height", 0)

        # 优先大尺寸正方形图标（配色分析需要足够像素）
        size_bonus = 0
        if w >= 512 and h >= 512:
            size_bonus = 50
        elif 128 <= w <= 512 and 128 <= h <= 512:
            size_bonus = 40
        elif 64 <= w < 128 and 64 <= h < 128:
            size_bonus = 25
        elif 32 <= w < 64:
            size_bonus = 5

        aspect = icon.get("aspect_ratio", 1.0)
        if 0.9 <= aspect <= 1.1:
            size_bonus += 10

        candidates.append((score + size_bonus, w * h, icon))

    if not candidates:
        # fallback: 任何非 SVG 图标
        for icon in icons:
            if icon.get("format") != "svg" and icon.get("image_bytes"):
                return icon["image_bytes"]
        return None

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]["image_bytes"]
