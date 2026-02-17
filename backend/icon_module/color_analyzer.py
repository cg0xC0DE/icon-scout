"""
IconScout Service - 图标配色分析器
从图标图片中提取主色调，输出多种颜色表达体系。
"""

import io
import logging
from collections import Counter

from PIL import Image

from icon_module.config import COLOR_CLUSTER_COUNT, COLOR_SAMPLE_SIZE, COLOR_MIN_PERCENTAGE

logger = logging.getLogger(__name__)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{r:02x}{g:02x}{b:02x}"


def rgb_to_hsl(r: int, g: int, b: int) -> tuple:
    r_, g_, b_ = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(r_, g_, b_), min(r_, g_, b_)
    l = (mx + mn) / 2.0

    if mx == mn:
        h = s = 0.0
    else:
        d = mx - mn
        s = d / (2.0 - mx - mn) if l > 0.5 else d / (mx + mn)
        if mx == r_:
            h = (g_ - b_) / d + (6 if g_ < b_ else 0)
        elif mx == g_:
            h = (b_ - r_) / d + 2
        else:
            h = (r_ - g_) / d + 4
        h /= 6.0

    return (round(h * 360), round(s * 100), round(l * 100))


def rgb_to_hsv(r: int, g: int, b: int) -> tuple:
    r_, g_, b_ = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(r_, g_, b_), min(r_, g_, b_)
    v = mx
    d = mx - mn
    s = 0 if mx == 0 else d / mx

    if mx == mn:
        h = 0
    elif mx == r_:
        h = (g_ - b_) / d + (6 if g_ < b_ else 0)
    elif mx == g_:
        h = (b_ - r_) / d + 2
    else:
        h = (r_ - g_) / d + 4
    h /= 6.0

    return (round(h * 360), round(s * 100), round(v * 100))


def rgb_to_cmyk(r: int, g: int, b: int) -> tuple:
    if r == 0 and g == 0 and b == 0:
        return (0, 0, 0, 100)
    r_, g_, b_ = r / 255.0, g / 255.0, b / 255.0
    k = 1 - max(r_, g_, b_)
    c = (1 - r_ - k) / (1 - k)
    m = (1 - g_ - k) / (1 - k)
    y = (1 - b_ - k) / (1 - k)
    return (round(c * 100), round(m * 100), round(y * 100), round(k * 100))


def _color_name_approx(r: int, g: int, b: int) -> str:
    """简单的颜色名称近似"""
    h, s, l = rgb_to_hsl(r, g, b)
    if s < 10:
        if l < 20:
            return "Black"
        elif l < 40:
            return "Dark Gray"
        elif l < 60:
            return "Gray"
        elif l < 80:
            return "Light Gray"
        else:
            return "White"
    if h < 15 or h >= 345:
        return "Red"
    elif h < 45:
        return "Orange"
    elif h < 65:
        return "Yellow"
    elif h < 160:
        return "Green"
    elif h < 200:
        return "Cyan"
    elif h < 260:
        return "Blue"
    elif h < 290:
        return "Purple"
    elif h < 345:
        return "Pink"
    return "Unknown"


def analyze_colors(image_bytes: bytes) -> list[dict]:
    """
    分析图片的主色调。
    返回格式:
    [
        {
            "rank": 1,
            "percentage": 35.2,
            "name": "Blue",
            "rgb": {"r": 0, "g": 122, "b": 255},
            "hex": "#007aff",
            "hsl": {"h": 210, "s": 100, "l": 50},
            "hsv": {"h": 210, "s": 100, "v": 100},
            "cmyk": {"c": 100, "m": 52, "y": 0, "k": 0},
            "css": "rgb(0, 122, 255)"
        },
        ...
    ]
    """
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    except Exception as e:
        logger.error(f"无法打开图片: {e}")
        return []

    # 缩小图片加速处理
    img.thumbnail((200, 200))
    pixels = list(img.getdata())

    # 过滤透明像素（alpha < 128），量化颜色
    color_tuples = []
    for r, g, b, a in pixels:
        if a < 128:
            continue
        qr = min((r // 16) * 16 + 8, 255)
        qg = min((g // 16) * 16 + 8, 255)
        qb = min((b // 16) * 16 + 8, 255)
        color_tuples.append((qr, qg, qb))

    if not color_tuples:
        return []

    # 统计颜色频率
    counter = Counter(color_tuples)
    total = len(color_tuples)

    # 取前 N 个主色
    top_colors = counter.most_common(COLOR_CLUSTER_COUNT * 3)

    # 合并相近颜色
    merged = []
    for color, count in top_colors:
        r, g, b = int(color[0]), int(color[1]), int(color[2])
        pct = round(count / total * 100, 1)
        if pct < COLOR_MIN_PERCENTAGE:
            continue

        # 检查是否与已有颜色太接近
        too_close = False
        for existing in merged:
            er, eg, eb = existing["rgb"]["r"], existing["rgb"]["g"], existing["rgb"]["b"]
            dist = ((r - er) ** 2 + (g - eg) ** 2 + (b - eb) ** 2) ** 0.5
            if dist < 40:
                existing["percentage"] += pct
                too_close = True
                break

        if not too_close:
            merged.append({
                "percentage": pct,
                "name": _color_name_approx(r, g, b),
                "rgb": {"r": r, "g": g, "b": b},
                "hex": rgb_to_hex(r, g, b),
                "hsl": dict(zip(["h", "s", "l"], rgb_to_hsl(r, g, b))),
                "hsv": dict(zip(["h", "s", "v"], rgb_to_hsv(r, g, b))),
                "cmyk": dict(zip(["c", "m", "y", "k"], rgb_to_cmyk(r, g, b))),
                "css": f"rgb({r}, {g}, {b})",
            })

    # 排序并编号
    merged.sort(key=lambda x: x["percentage"], reverse=True)
    for i, c in enumerate(merged[:COLOR_CLUSTER_COUNT]):
        c["rank"] = i + 1

    return merged[:COLOR_CLUSTER_COUNT]
