"""
IconScout Service - 图标爬虫
按策略优先级从全网收集厂商图标，尽可能收集所有尺寸。
"""

import io
import re
import json
import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from bs4 import BeautifulSoup
from PIL import Image

from icon_module.config import (
    SCRAPER_USER_AGENT,
    SCRAPER_TIMEOUT,
    SCRAPER_MAX_RETRIES,
    SCRAPER_THREAD_POOL_SIZE,
    KNOWN_BRANDS,
    GITHUB_TOKEN,
)
from icon_module.icon_filter import filter_and_sort, pick_best_for_color_analysis

logger = logging.getLogger(__name__)

_session = requests.Session()
_session.headers.update({
    "User-Agent": SCRAPER_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/*,*/*;q=0.8",
})


def _get(url: str, **kwargs) -> requests.Response | None:
    for attempt in range(SCRAPER_MAX_RETRIES):
        try:
            resp = _session.get(url, timeout=SCRAPER_TIMEOUT, allow_redirects=True, **kwargs)
            if resp.status_code == 200:
                return resp
            if resp.status_code in (403, 429):
                logger.debug(f"限速/禁止 {resp.status_code}: {url}")
                break  # 不重试限速响应
        except Exception as e:
            logger.debug(f"请求失败 (attempt {attempt+1}): {url} - {e}")
    return None


def _get_github(url: str) -> requests.Response | None:
    """带 GitHub Token 认证的 GET 请求（5000 次/小时）"""
    headers = {}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"token {GITHUB_TOKEN}"
        headers["Accept"] = "application/vnd.github.v3+json"
    return _get(url, headers=headers)


def _abs_url(base: str, href: str) -> str:
    if not href:
        return ""
    if href.startswith("data:"):
        return href
    return urllib.parse.urljoin(base, href)


def _download_image(url: str) -> tuple[bytes, str, int, int] | None:
    """下载图片，返回 (bytes, ext, width, height) 或 None"""
    if url.startswith("data:"):
        # data URI
        try:
            header, data = url.split(",", 1)
            import base64
            img_bytes = base64.b64decode(data)
            img = Image.open(io.BytesIO(img_bytes))
            ext = "png" if "png" in header else "ico" if "ico" in header else "svg" if "svg" in header else "png"
            return img_bytes, ext, img.width, img.height
        except Exception:
            return None

    resp = _get(url)
    if not resp:
        return None

    content_type = resp.headers.get("Content-Type", "")
    img_bytes = resp.content

    if len(img_bytes) < 100:
        return None

    # 跳过 HTML 页面（web search 结果可能是网页而非图片）
    if "text/html" in content_type:
        logger.debug(f"跳过 HTML 页面: {url}")
        return None

    # 确定扩展名
    is_svg = "svg" in content_type or url.endswith(".svg")
    if is_svg:
        return img_bytes, "svg", 0, 0
    if "icon" in content_type or url.endswith(".ico"):
        ext = "ico"
    elif "png" in content_type or url.endswith(".png"):
        ext = "png"
    elif "jpeg" in content_type or "jpg" in content_type:
        ext = "jpg"
    elif "gif" in content_type:
        ext = "gif"
    elif "webp" in content_type:
        ext = "webp"
    else:
        ext = "png"

    # 始终尝试用 Pillow 解析实际尺寸
    try:
        img = Image.open(io.BytesIO(img_bytes))
        return img_bytes, ext, img.width, img.height
    except Exception:
        # Pillow 无法解析，可能不是有效图片
        logger.debug(f"Pillow 无法解析: {url} (content-type: {content_type})")
        return None


def _probe_domain(domain: str) -> bool:
    """快速探测域名是否可达（5秒超时，不重试）"""
    try:
        resp = _session.get(f"https://{domain}", timeout=5, allow_redirects=True)
        return resp.status_code == 200
    except Exception:
        return False


def _resolve_domain(vendor_name: str) -> str | None:
    """解析品牌名称到域名"""
    key = vendor_name.lower().strip()

    # 1) 精确匹配已知品牌（直接返回，不验证）
    if key in KNOWN_BRANDS:
        return KNOWN_BRANDS[key]["domain"]

    # 2) 别名匹配
    for brand_key, info in KNOWN_BRANDS.items():
        aliases = [a.lower() for a in info.get("aliases", [])]
        if key in aliases:
            return info["domain"]

    # 3) LLM 辅助域名解析（信任 LLM 结果，快速验证即可）
    try:
        from icon_module.llm_helper import llm_resolve_domain
        domain = llm_resolve_domain(vendor_name)
        if domain:
            if _probe_domain(domain):
                logger.info(f"LLM 解析域名（已验证）: {vendor_name} -> {domain}")
                return domain
            else:
                # LLM 给的域名访问不了，仍然信任（可能是网络问题）
                logger.info(f"LLM 解析域名（未验证）: {vendor_name} -> {domain}")
                return domain
    except Exception as e:
        logger.debug(f"LLM 域名解析失败: {e}")

    # 4) 猜测常见后缀（英文品牌 fallback，快速探测）
    ascii_key = key.replace(" ", "")
    if ascii_key.isascii():
        for suffix in [".com", ".ai", ".io", ".co", ".cn", ".com.cn"]:
            domain = f"{ascii_key}{suffix}"
            if _probe_domain(domain):
                return domain

    return None


# ============================================================
# URL 输入解析
# ============================================================
def _parse_url_input(raw_input: str) -> tuple[str | None, str | None]:
    """检测输入是否为 URL，返回 (domain, inferred_brand_name) 或 (None, None)"""
    stripped = raw_input.strip()
    if not (stripped.startswith("http://") or stripped.startswith("https://")):
        return None, None
    try:
        parsed = urllib.parse.urlparse(stripped)
        domain = parsed.netloc
        if not domain:
            return None, None
        brand = _infer_brand_from_url(parsed)
        return domain, brand
    except Exception:
        return None, None


def _infer_brand_from_url(parsed: urllib.parse.ParseResult) -> str:
    """从 URL 推断品牌名
    e.g. hermes-agent.nousresearch.com → 'hermes agent'
         github.com/NousResearch/hermes-agent → 'hermes agent'
         notion.so → 'notion'
    """
    host = parsed.netloc.lower()
    parts = host.split(".")
    # 去掉 www
    if parts[0] == "www":
        parts = parts[1:]
    # 子域名产品站：sub.parent.tld — 取子域名部分
    # 但排除常见非品牌子域名
    skip_subs = {"api", "docs", "blog", "app", "cdn", "static", "www", "mail", "m"}
    if len(parts) >= 3:
        sub = parts[0]
        if sub not in skip_subs:
            return sub.replace("-", " ").replace("_", " ")
    # 主域名
    main = parts[0] if parts else host
    # 如果 URL 有路径，可能是 github.com/org/repo 格式
    path_parts = [p for p in parsed.path.strip("/").split("/") if p]
    if "github.com" in host and len(path_parts) >= 2:
        return path_parts[1].replace("-", " ").replace("_", " ")
    return main.replace("-", " ").replace("_", " ")


# ============================================================
# 策略 1: 官网 meta/link 标签
# ============================================================
def _strategy_official_meta(domain: str) -> list[dict]:
    """从官网 HTML 的 meta/link 标签提取图标"""
    results = []
    base_url = f"https://{domain}"
    resp = _get(base_url)
    if not resp:
        return results

    soup = BeautifulSoup(resp.text, "html.parser")

    # <link rel="icon" ...> / <link rel="shortcut icon" ...> / <link rel="apple-touch-icon" ...>
    icon_rels = ["icon", "shortcut icon", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon"]
    for link in soup.find_all("link", rel=True):
        rel_values = [r.lower() for r in (link.get("rel") if isinstance(link.get("rel"), list) else [link.get("rel")])]
        if any(r in icon_rels for r in rel_values):
            href = link.get("href", "")
            if href:
                url = _abs_url(base_url, href)
                sizes = link.get("sizes", "any")
                results.append({
                    "url": url,
                    "source": "meta_link",
                    "sizes": sizes,
                    "rel": " ".join(rel_values),
                })

    # <meta property="og:image" ...>
    for meta in soup.find_all("meta"):
        prop = meta.get("property", "") or meta.get("name", "")
        if prop.lower() in ["og:image", "twitter:image", "msapplication-tileimage"]:
            content = meta.get("content", "")
            if content:
                results.append({
                    "url": _abs_url(base_url, content),
                    "source": f"meta_{prop}",
                    "sizes": "any",
                    "rel": prop,
                })

    # <meta name="msapplication-TileImage" ...>
    for meta in soup.find_all("meta", attrs={"name": re.compile(r"msapplication", re.I)}):
        content = meta.get("content", "")
        if content and ("image" in meta.get("name", "").lower() or "logo" in content.lower()):
            results.append({
                "url": _abs_url(base_url, content),
                "source": "msapplication",
                "sizes": "any",
                "rel": meta.get("name", ""),
            })

    # 页面内 <img> 标签：navbar/header 中的 logo 图片（Docusaurus 等框架）
    seen_urls = {r["url"] for r in results}
    logo_kw = re.compile(r"logo|brand|icon|mark", re.I)
    for img in soup.find_all("img", src=True):
        src = img.get("src", "")
        alt = img.get("alt", "")
        cls = " ".join(img.get("class", []))
        parent_cls = " ".join(img.parent.get("class", [])) if img.parent else ""
        context = f"{src} {alt} {cls} {parent_cls}"
        if logo_kw.search(context):
            abs_src = _abs_url(base_url, src)
            if abs_src not in seen_urls:
                seen_urls.add(abs_src)
                results.append({
                    "url": abs_src,
                    "source": "page_img_logo",
                    "sizes": "any",
                    "rel": f"img:{alt or cls}",
                })

    return results


# ============================================================
# 策略 2: Web App Manifest
# ============================================================
def _strategy_manifest(domain: str) -> list[dict]:
    """从 manifest.json / site.webmanifest 提取图标"""
    results = []
    base_url = f"https://{domain}"

    # 先从 HTML 找 manifest 链接
    resp = _get(base_url)
    manifest_url = None
    if resp:
        soup = BeautifulSoup(resp.text, "html.parser")
        link = soup.find("link", rel="manifest")
        if link and link.get("href"):
            manifest_url = _abs_url(base_url, link["href"])

    # 常见 manifest 路径
    candidates = [manifest_url] if manifest_url else []
    candidates += [
        f"{base_url}/manifest.json",
        f"{base_url}/site.webmanifest",
        f"{base_url}/manifest.webmanifest",
    ]

    for url in candidates:
        if not url:
            continue
        resp = _get(url)
        if not resp:
            continue
        try:
            data = resp.json()
            for icon in data.get("icons", []):
                src = icon.get("src", "")
                if src:
                    results.append({
                        "url": _abs_url(url, src),
                        "source": "manifest",
                        "sizes": icon.get("sizes", "any"),
                        "rel": icon.get("type", ""),
                    })
            break
        except Exception:
            continue

    return results


# ============================================================
# 策略 3: /favicon.ico 直接访问
# ============================================================
def _strategy_favicon_fallback(domain: str) -> list[dict]:
    url = f"https://{domain}/favicon.ico"
    resp = _get(url)
    if resp and len(resp.content) > 100:
        return [{"url": url, "source": "favicon_fallback", "sizes": "16x16", "rel": "icon"}]
    return []


# ============================================================
# 策略 4: Google Favicon API
# ============================================================
def _strategy_google_favicon(domain: str) -> list[dict]:
    results = []
    for size in [16, 32, 64, 128, 256]:
        url = f"https://www.google.com/s2/favicons?domain={domain}&sz={size}"
        results.append({
            "url": url,
            "source": "google_favicon_api",
            "sizes": f"{size}x{size}",
            "rel": "icon",
        })
    return results


# ============================================================
# 策略 5: Clearbit Logo API
# ============================================================
def _strategy_clearbit(domain: str) -> list[dict]:
    url = f"https://logo.clearbit.com/{domain}"
    resp = _get(url)
    if resp and len(resp.content) > 100:
        return [{"url": url, "source": "clearbit_logo_api", "sizes": "any", "rel": "logo"}]
    return []


# ============================================================
# 策略 6: DuckDuckGo Icon API
# ============================================================
def _strategy_duckduckgo(domain: str) -> list[dict]:
    url = f"https://icons.duckduckgo.com/ip3/{domain}.ico"
    resp = _get(url)
    if resp and len(resp.content) > 100:
        return [{"url": url, "source": "duckduckgo_icon_api", "sizes": "any", "rel": "icon"}]
    return []


# ============================================================
# 策略 7: GitHub 组织/用户头像
# ============================================================
def _strategy_github_avatar(vendor_name: str) -> list[dict]:
    """尝试从 GitHub 获取组织/用户头像。
    使用 github.com/{name}.png（重定向到头像，无 API 限速），
    以及 Search API（单独限速）作为备选。"""
    results = []
    key = vendor_name.lower().strip()

    # 方法 1：直接探测 github.com/{name}.png（无需 API，通过 302 重定向获取头像）
    candidates = [key, key.replace(" ", ""), key.replace(" ", "-")]
    for name in candidates:
        url = f"https://github.com/{name}.png?size=420"
        resp = _get(url)
        if resp and len(resp.content) > 500:
            content_type = resp.headers.get("Content-Type", "")
            if "image" in content_type:
                results.append({
                    "url": url,
                    "source": "github_org_avatar",
                    "sizes": "420x420",
                    "rel": "avatar",
                })
                return results

    # 方法 2：Search API 备选（找到相关仓库的 owner 头像）
    try:
        search_url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(vendor_name)}&sort=stars&per_page=3"
        resp = _get_github(search_url)
        if resp:
            data = resp.json()
            for repo in data.get("items", []):
                avatar = repo.get("owner", {}).get("avatar_url", "")
                if avatar:
                    # 请求大尺寸头像
                    avatar_sized = avatar.split("?")[0] + "?s=420&v=4"
                    results.append({
                        "url": avatar_sized,
                        "source": "github_org_avatar",
                        "sizes": "420x420",
                        "rel": "avatar",
                    })
                    break
    except Exception:
        pass

    return results


# ============================================================
# 策略 8: 应用商店图标 (Apple iTunes Search API)
# ============================================================
def _strategy_app_store(vendor_name: str) -> list[dict]:
    """从 Apple iTunes Search API 获取 App 图标（高清正方形，适合配色分析）"""
    results = []
    query = urllib.parse.quote(vendor_name)
    url = f"https://itunes.apple.com/search?term={query}&entity=software&limit=3"
    resp = _get(url)
    if not resp:
        return results
    try:
        data = resp.json()
        for item in data.get("results", []):
            icon_url = item.get("artworkUrl512") or item.get("artworkUrl100", "")
            if icon_url:
                # 替换为最大尺寸
                icon_url_1024 = icon_url.replace("512x512", "1024x1024").replace("100x100", "1024x1024")
                results.append({
                    "url": icon_url_1024,
                    "source": "app_store",
                    "sizes": "1024x1024",
                    "rel": f"app:{item.get('trackName', '')}",
                })
            if results:
                break  # 只取第一个匹配的 App
    except Exception as e:
        logger.debug(f"App Store 搜索失败: {e}")
    return results


# ============================================================
# 策略 9: 全网搜索图标
# ============================================================
def _strategy_web_search(vendor_name: str) -> list[dict]:
    """通过 DuckDuckGo HTML 搜索图标，多关键词组合提高命中率"""
    results = []
    seen = set()
    queries = [
        f"{vendor_name} logo png svg",
        f"{vendor_name} official logo",
        f"site:github.com {vendor_name} logo",
    ]
    for query in queries:
        search_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
        resp = _get(search_url)
        if not resp:
            continue
        soup = BeautifulSoup(resp.text, "html.parser")
        for a in soup.find_all("a", class_="result__a", limit=5):
            href = a.get("href", "")
            if href:
                parsed = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                actual_url = parsed.get("uddg", [href])[0]
                if actual_url in seen:
                    continue
                seen.add(actual_url)
                if any(kw in actual_url.lower() for kw in [".png", ".svg", ".ico", "logo", "icon", "brand"]):
                    results.append({
                        "url": actual_url,
                        "source": "web_search",
                        "sizes": "any",
                        "rel": "search_result",
                    })
        if len(results) >= 5:
            break
    return results


# ============================================================
# 策略 10: GitHub 仓库静态资源搜索
# ============================================================
def _strategy_github_repo_logo(vendor_name: str) -> list[dict]:
    """搜索 GitHub 仓库，用 Git Tree API（认证后 5000 次/小时）扫描全部文件，
    查找静态目录中的 logo/icon 图片。无 Token 时回退到直接探测常见路径。"""
    results = []
    logo_keywords = ["logo", "icon", "brand", "favicon"]
    image_exts = {".png", ".svg", ".jpg", ".jpeg", ".webp", ".ico"}
    static_prefixes = [
        "static/img/", "static/images/", "public/", "assets/",
        "docs/static/img/", "website/static/img/", "images/", ".github/",
    ]
    try:
        search_url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(vendor_name)}&sort=stars&per_page=3"
        resp = _get_github(search_url)
        if not resp:
            return results
        data = resp.json()
        for repo in data.get("items", []):
            full_name = repo.get("full_name", "")
            default_branch = repo.get("default_branch", "main")
            if not full_name:
                continue
            # 方法 1：Tree API（需要 Token）
            tree_url = f"https://api.github.com/repos/{full_name}/git/trees/{default_branch}?recursive=1"
            tree_resp = _get_github(tree_url)
            if tree_resp:
                tree_data = tree_resp.json()
                for item in tree_data.get("tree", []):
                    if item.get("type") != "blob":
                        continue
                    fpath = item.get("path", "")
                    fname = fpath.rsplit("/", 1)[-1].lower() if "/" in fpath else fpath.lower()
                    if not any(fpath.startswith(prefix) for prefix in static_prefixes):
                        continue
                    ext = "." + fname.rsplit(".", 1)[-1] if "." in fname else ""
                    if ext not in image_exts:
                        continue
                    if any(kw in fname for kw in logo_keywords):
                        download_url = f"https://raw.githubusercontent.com/{full_name}/{default_branch}/{fpath}"
                        results.append({
                            "url": download_url,
                            "source": "github_repo_logo",
                            "sizes": "any",
                            "rel": f"repo:{full_name}/{fpath}",
                        })
            else:
                # 方法 2：回退到直接探测 raw URL（无需 Core API）
                raw_base = f"https://raw.githubusercontent.com/{full_name}/{default_branch}"
                for fpath in [
                    "website/static/img/logo.png", "website/static/img/logo.svg",
                    "static/img/logo.png", "static/img/logo.svg",
                    "public/logo.png", "public/logo.svg",
                    "assets/logo.png", "assets/logo.svg",
                    ".github/logo.png", ".github/icon.png",
                ]:
                    url = f"{raw_base}/{fpath}"
                    probe = _get(url)
                    if probe and len(probe.content) > 100:
                        results.append({
                            "url": url,
                            "source": "github_repo_logo",
                            "sizes": "any",
                            "rel": f"repo:{full_name}/{fpath}",
                        })
            if results:
                break
    except Exception as e:
        logger.debug(f"GitHub Repo Logo 搜索失败: {e}")
    return results


# ============================================================
# 策略 11: Logo 聚合 API (Simple Icons + Logo.dev)
# ============================================================
def _strategy_logo_aggregators(vendor_name: str, domain: str | None = None) -> list[dict]:
    """尝试从 logo 聚合服务获取图标"""
    results = []
    key = vendor_name.lower().strip().replace(" ", "")
    slug = vendor_name.lower().strip().replace(" ", "-")

    # Simple Icons — 大量科技品牌的 SVG
    for name_variant in [key, slug]:
        si_url = f"https://cdn.simpleicons.org/{name_variant}"
        resp = _get(si_url)
        if resp and len(resp.content) > 50 and "svg" in resp.headers.get("Content-Type", ""):
            results.append({
                "url": si_url,
                "source": "simple_icons",
                "sizes": "any",
                "rel": "svg_logo",
            })
            break

    # Logo.dev — 域名到 logo
    if domain:
        logo_dev_url = f"https://img.logo.dev/{domain}?token=pk_anonymous&format=png&size=512"
        resp = _get(logo_dev_url)
        if resp and len(resp.content) > 500:
            content_type = resp.headers.get("Content-Type", "")
            if "image" in content_type and "html" not in content_type:
                results.append({
                    "url": logo_dev_url,
                    "source": "logo_dev",
                    "sizes": "512x512",
                    "rel": "logo",
                })

    return results


# ============================================================
# 主入口：收集图标
# ============================================================
# ============================================================
# 策略名称的中文描述（用于前端展示）
# ============================================================
STRATEGY_LABELS = {
    "official_website_meta": "官网 HTML Meta/Link 标签",
    "official_website_manifest": "Web App Manifest",
    "favicon_fallback": "Favicon 直接访问",
    "google_favicon_api": "Google Favicon API",
    "clearbit_logo_api": "Clearbit Logo API",
    "duckduckgo_icon_api": "DuckDuckGo Icon API",
    "github_avatar": "GitHub 组织/用户头像",
    "app_store": "App Store 应用图标",
    "web_search_icon": "全网搜索 Logo",
    "github_repo_logo": "GitHub 仓库资源",
    "logo_aggregators": "Logo 聚合 API",
}


def collect_icons(vendor_name: str, progress_callback=None) -> dict:
    """
    收集指定厂商的所有图标。
    progress_callback(step_dict): 可选回调，每个阶段调用以报告进度。
    返回:
    {
        "vendor": "openai",
        "domain": "openai.com",
        "icons": [...],
        "search_meta": { ... }
    }
    """
    def _report(phase, strategy_name=None, message="", count=None, total_strategies=None, current_index=None):
        if progress_callback:
            step = {"phase": phase, "message": message}
            if strategy_name:
                step["strategy"] = strategy_name
                step["strategy_label"] = STRATEGY_LABELS.get(strategy_name, strategy_name)
            if count is not None:
                step["count"] = count
            if total_strategies is not None:
                step["total"] = total_strategies
            if current_index is not None:
                step["index"] = current_index
            progress_callback(step)

    logger.info(f"开始收集图标: {vendor_name}")

    # URL 输入检测：如果用户直接粘贴 URL，提取域名并推断品牌名
    url_domain, url_brand = _parse_url_input(vendor_name)
    if url_domain:
        logger.info(f"URL 输入检测: domain={url_domain}, brand={url_brand}")
        _report("resolve", message=f"检测到 URL 输入，域名: {url_domain}")
        domain = url_domain
        vendor_name = url_brand or url_domain.split(".")[0]
        _report("resolve_done", message=f"已定位域名: {domain}，推断品牌: {vendor_name}")
    else:
        _report("resolve", message=f"正在解析 {vendor_name} 的官网域名...")
        domain = _resolve_domain(vendor_name)
        if not domain:
            logger.warning(f"无法解析域名: {vendor_name}，将仅使用品牌名搜索")
            _report("resolve_done", message=f"无法解析 {vendor_name} 的域名，将仅通过品牌名搜索")
        else:
            logger.info(f"解析域名: {vendor_name} -> {domain}")
            _report("resolve_done", message=f"已定位官网: {domain}")

    # 顺序执行各策略（顺序以便实时反馈每一步）
    all_candidates = []
    strategies = []
    # 域名相关策略（仅当有域名时执行）
    if domain:
        strategies += [
            ("official_website_meta", lambda: _strategy_official_meta(domain)),
            ("official_website_manifest", lambda: _strategy_manifest(domain)),
            ("favicon_fallback", lambda: _strategy_favicon_fallback(domain)),
            ("google_favicon_api", lambda: _strategy_google_favicon(domain)),
            ("clearbit_logo_api", lambda: _strategy_clearbit(domain)),
            ("duckduckgo_icon_api", lambda: _strategy_duckduckgo(domain)),
        ]
    # 品牌名相关策略（始终执行）
    strategies += [
        ("github_avatar", lambda: _strategy_github_avatar(vendor_name)),
        ("app_store", lambda: _strategy_app_store(vendor_name)),
        ("web_search_icon", lambda: _strategy_web_search(vendor_name)),
        ("github_repo_logo", lambda: _strategy_github_repo_logo(vendor_name)),
        ("logo_aggregators", lambda: _strategy_logo_aggregators(vendor_name, domain)),
    ]
    total = len(strategies)

    for idx, (name, fn) in enumerate(strategies):
        label = STRATEGY_LABELS.get(name, name)
        _report("strategy_start", strategy_name=name,
                message=f"正在搜索: {label}...",
                total_strategies=total, current_index=idx + 1)
        try:
            candidates = fn()
            logger.info(f"策略 {name}: 找到 {len(candidates)} 个候选")
            all_candidates.extend(candidates)
            _report("strategy_done", strategy_name=name,
                    message=f"{label}: 找到 {len(candidates)} 个候选图标",
                    count=len(candidates), total_strategies=total, current_index=idx + 1)
        except Exception as e:
            logger.warning(f"策略 {name} 失败: {e}")
            _report("strategy_done", strategy_name=name,
                    message=f"{label}: 搜索失败",
                    count=0, total_strategies=total, current_index=idx + 1)

    # 去重（按 URL）
    seen_urls = set()
    unique_candidates = []
    for c in all_candidates:
        url = c["url"]
        if url not in seen_urls and not url.startswith("data:"):
            seen_urls.add(url)
            unique_candidates.append(c)

    logger.info(f"共找到 {len(unique_candidates)} 个唯一候选图标")
    _report("download", message=f"正在下载并验证 {len(unique_candidates)} 个候选图标...")

    # 下载并验证
    icons = []
    for candidate in unique_candidates:
        result = _download_image(candidate["url"])
        if result:
            img_bytes, ext, w, h = result
            size_label = f"{w}x{h}" if w > 0 else "vector" if ext == "svg" else f"icon_{len(icons)}"
            icons.append({
                "url": candidate["url"],
                "source": candidate["source"],
                "sizes": f"{w}x{h}" if w > 0 else ("vector" if ext == "svg" else candidate.get("sizes", "unknown")),
                "width": w,
                "height": h,
                "format": ext,
                "file_size": len(img_bytes),
                "image_bytes": img_bytes,
                "size_label": size_label,
            })

    # 启发式过滤 + 排序（过滤横幅图、OG 图等）
    _report("filtering", message=f"正在过滤和评估 {len(icons)} 个图标的质量...")
    pre_filter_count = len(icons)
    icons = filter_and_sort(icons, min_score=25)
    logger.info(f"过滤后: {pre_filter_count} -> {len(icons)} 个图标")

    # LLM 辅助排序（如果可用）
    try:
        from icon_module.llm_helper import is_llm_available, llm_rank_icons
        if is_llm_available() and len(icons) > 1:
            _report("llm_ranking", message="正在用 AI 评估图标可信度...")
            from urllib.parse import urlparse
            meta_for_llm = []
            for i, icon in enumerate(icons):
                meta_for_llm.append({
                    "index": i,
                    "source": icon["source"],
                    "width": icon.get("width", 0),
                    "height": icon.get("height", 0),
                    "format": icon.get("format", ""),
                    "url_path": urlparse(icon["url"]).path,
                    "aspect_ratio": icon.get("aspect_ratio", 1.0),
                })
            ranked_indices = llm_rank_icons(vendor_name, meta_for_llm)
            if ranked_indices:
                # 按 LLM 排序重排
                reordered = []
                used = set()
                for idx in ranked_indices:
                    if 0 <= idx < len(icons):
                        reordered.append(icons[idx])
                        used.add(idx)
                # 追加 LLM 未提及的
                for i, icon in enumerate(icons):
                    if i not in used:
                        reordered.append(icon)
                icons = reordered
                logger.info(f"LLM 排序完成，最佳图标来源: {icons[0]['source'] if icons else 'N/A'}")
    except Exception as e:
        logger.debug(f"LLM 排序跳过: {e}")

    logger.info(f"最终获取 {len(icons)} 个有效图标")
    _report("done", message=f"搜索完成！共获取 {len(icons)} 个有效图标")

    return {
        "vendor": vendor_name,
        "domain": domain,
        "icons": icons,
        "search_meta": {
            "total_candidates": len(all_candidates),
            "unique_candidates": len(unique_candidates),
            "downloaded": len(icons),
            "strategies_used": [s[0] for s in strategies],
        },
    }
