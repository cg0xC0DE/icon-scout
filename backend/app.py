"""
IconScout Service - 主服务入口
图标收集与配色分析 API
"""

import os
import sys
import json
import base64
import logging
import threading
import queue
from datetime import datetime

from flask import Flask, request, jsonify, send_file, send_from_directory, Response
from flask_cors import CORS

from icon_module.config import (
    SERVICE_HOST,
    SERVICE_PORT,
    DEBUG_MODE,
    CORS_ORIGINS,
    LOCAL_STORAGE_DIR,
)
from icon_module.storage import (
    get_icon_meta,
    save_icon_meta,
    save_icon_file,
    read_icon_file,
    create_task,
    update_task,
    append_task_progress,
    get_task,
    list_tasks,
)
from icon_module.scraper import collect_icons
from icon_module.color_analyzer import analyze_colors
from icon_module.icon_filter import pick_best_for_color_analysis

# ============================================================
# SSE 进度队列管理
# ============================================================
_task_queues: dict[str, list[queue.Queue]] = {}
_task_queues_lock = threading.Lock()

# ============================================================
# 日志配置
# ============================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("iconscout")

# ============================================================
# Flask App
# ============================================================
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
CORS(app, origins=CORS_ORIGINS)


# ============================================================
# 前端页面
# ============================================================
@app.route("/")
def serve_index():
    return send_from_directory(FRONTEND_DIR, "index.html")


# ============================================================
# API: 查询图标
# ============================================================
@app.route("/api/icon/search", methods=["GET"])
def search_icon():
    """
    查询图标。
    参数: ?vendor=openai
    返回:
    - 库存有: 图标信息 + 配色方案
    - 库存无: 创建异步任务，返回 task_id
    """
    vendor = request.args.get("vendor", "").strip()
    if not vendor:
        return jsonify({"error": "缺少 vendor 参数"}), 400

    force = request.args.get("force", "").strip() == "1"

    # 查库存
    meta = get_icon_meta(vendor)
    if meta and meta.get("icons") and not force:
        logger.info(f"命中缓存: {vendor}")
        # 构建返回数据（不含 image_bytes）
        result = {
            "status": "found",
            "vendor": meta.get("vendor", vendor),
            "domain": meta.get("domain"),
            "icons": [],
            "colors": meta.get("colors", []),
            "brand_colors": meta.get("brand_colors", []),
            "color_review": meta.get("color_review", {}),
            "search_meta": meta.get("search_meta", {}),
            "updated_at": meta.get("updated_at", ""),
        }
        for icon in meta.get("icons", []):
            icon_info = {k: v for k, v in icon.items() if k != "image_bytes"}
            # 构建访问 URL
            if icon.get("local_filename"):
                icon_info["download_url"] = f"/api/icon/file/{vendor}/{icon['local_filename']}"
            result["icons"].append(icon_info)
        return jsonify(result)

    # 库存没有，创建异步任务
    logger.info(f"未命中缓存，创建异步任务: {vendor}")
    task_id = create_task(vendor)

    # 启动后台线程执行收集
    thread = threading.Thread(target=_async_collect, args=(vendor, task_id), daemon=True)
    thread.start()

    return jsonify({
        "status": "task_created",
        "task_id": task_id,
        "message": f"图标搜索任务已创建，正在全网搜索 {vendor} 的图标...",
    })


def _broadcast_progress(task_id: str, step: dict):
    """广播进度事件到所有监听该任务的 SSE 客户端。"""
    with _task_queues_lock:
        queues = _task_queues.get(task_id, [])
        for q in queues:
            try:
                q.put_nowait(step)
            except queue.Full:
                pass


def _async_collect(vendor: str, task_id: str):
    """后台异步收集图标"""
    try:
        update_task(task_id, "running")
        logger.info(f"[Task {task_id}] 开始收集: {vendor}")

        def on_progress(step):
            append_task_progress(task_id, step)
            _broadcast_progress(task_id, step)

        # 收集图标
        result = collect_icons(vendor, progress_callback=on_progress)

        if not result["icons"]:
            update_task(task_id, "completed", {"vendor": vendor, "icons": [], "message": "未找到图标"})
            save_icon_meta(vendor, {
                "vendor": vendor,
                "domain": result.get("domain"),
                "icons": [],
                "colors": [],
                "search_meta": result.get("search_meta", {}),
            })
            _broadcast_progress(task_id, {"phase": "completed", "message": "搜索完成，未找到图标"})
            return

        on_progress({"phase": "saving", "message": "正在保存图标并分析配色..."})

        # 选择最佳图标做配色分析（在 pop image_bytes 之前）
        best_icon_bytes = pick_best_for_color_analysis(result["icons"])

        # 保存图标文件
        saved_icons = []
        for i, icon in enumerate(result["icons"]):
            img_bytes = icon.pop("image_bytes", None)
            if not img_bytes:
                continue

            size_label = icon.get("size_label", f"icon_{i}")
            ext = icon.get("format", "png")
            local_path = save_icon_file(vendor, img_bytes, ext, size_label)
            filename = os.path.basename(local_path)

            icon_record = {
                "url": icon["url"],
                "source": icon["source"],
                "sizes": icon.get("sizes", "any"),
                "width": icon.get("width", 0),
                "height": icon.get("height", 0),
                "format": ext,
                "file_size": len(img_bytes),
                "local_filename": filename,
                "quality_score": icon.get("quality_score", 50),
            }
            saved_icons.append(icon_record)

        # 配色分析（用最佳图标）
        all_colors = []
        if best_icon_bytes:
            all_colors = analyze_colors(best_icon_bytes)

        # LLM 品牌配色知识 + 配色审查
        brand_colors = []
        color_review = {}
        try:
            from icon_module.llm_helper import is_llm_available, llm_brand_colors, llm_review_colors
            if is_llm_available():
                on_progress({"phase": "llm_colors", "message": "正在用 AI 查询品牌官方配色..."})
                brand_colors = llm_brand_colors(vendor)
                on_progress({"phase": "llm_colors", "message": "正在用 AI 审查配色方案..."})
                color_review = llm_review_colors(vendor, all_colors, brand_colors)
        except Exception as e:
            logger.debug(f"LLM 配色处理失败: {e}")

        # 保存元数据
        meta = {
            "vendor": vendor,
            "domain": result.get("domain"),
            "icons": saved_icons,
            "colors": all_colors,
            "brand_colors": brand_colors,
            "color_review": color_review,
            "search_meta": result.get("search_meta", {}),
        }
        save_icon_meta(vendor, meta)

        update_task(task_id, "completed", {
            "vendor": vendor,
            "icon_count": len(saved_icons),
            "color_count": len(all_colors),
        })
        _broadcast_progress(task_id, {"phase": "completed", "message": f"搜索完成！{len(saved_icons)} 个图标，{len(all_colors)} 种配色"})
        logger.info(f"[Task {task_id}] 完成: {len(saved_icons)} 图标, {len(all_colors)} 色彩")

    except Exception as e:
        logger.error(f"[Task {task_id}] 失败: {e}", exc_info=True)
        update_task(task_id, "failed", {"error": str(e)})
        _broadcast_progress(task_id, {"phase": "error", "message": f"搜索失败: {str(e)}"})


# ============================================================
# API: 查询任务状态
# ============================================================
@app.route("/api/task/<task_id>", methods=["GET"])
def check_task(task_id):
    task = get_task(task_id)
    if not task:
        return jsonify({"error": "任务不存在"}), 404

    response = {
        "task_id": task_id,
        "status": task["status"],
        "vendor": task["vendor"],
        "created_at": task["created_at"],
        "progress": task.get("progress", []),
    }

    # 如果任务完成，附带图标数据
    if task["status"] == "completed":
        meta = get_icon_meta(task["vendor"])
        if meta and meta.get("icons"):
            response["data"] = {
                "vendor": meta.get("vendor"),
                "domain": meta.get("domain"),
                "icons": [],
                "colors": meta.get("colors", []),
                "brand_colors": meta.get("brand_colors", []),
                "color_review": meta.get("color_review", {}),
                "search_meta": meta.get("search_meta", {}),
            }
            for icon in meta.get("icons", []):
                icon_info = {k: v for k, v in icon.items() if k != "image_bytes"}
                if icon.get("local_filename"):
                    icon_info["download_url"] = f"/api/icon/file/{task['vendor']}/{icon['local_filename']}"
                response["data"]["icons"].append(icon_info)
        else:
            response["data"] = task.get("result", {})

    if task["status"] == "failed":
        response["error"] = task.get("result", {}).get("error", "未知错误")

    return jsonify(response)


# ============================================================
# API: SSE 实时进度流
# ============================================================
@app.route("/api/task/<task_id>/stream", methods=["GET"])
def task_stream(task_id):
    """SSE 端点，实时推送任务进度。"""
    task = get_task(task_id)
    if not task:
        return jsonify({"error": "任务不存在"}), 404

    q = queue.Queue(maxsize=100)

    # 注册队列
    with _task_queues_lock:
        if task_id not in _task_queues:
            _task_queues[task_id] = []
        _task_queues[task_id].append(q)

    def generate():
        try:
            # 先发送已有的进度步骤
            existing = task.get("progress", [])
            for step in existing:
                yield f"data: {json.dumps(step, ensure_ascii=False)}\n\n"

            # 如果任务已经结束，直接发送结束事件
            if task["status"] in ("completed", "failed"):
                yield f"data: {json.dumps({'phase': 'end', 'status': task['status']}, ensure_ascii=False)}\n\n"
                return

            # 监听新事件
            while True:
                try:
                    step = q.get(timeout=30)
                    yield f"data: {json.dumps(step, ensure_ascii=False)}\n\n"
                    if step.get("phase") in ("completed", "error"):
                        break
                except queue.Empty:
                    # 发送心跳保持连接
                    yield f"data: {json.dumps({'phase': 'heartbeat'})}\n\n"
                    # 检查任务是否已结束
                    current = get_task(task_id)
                    if current and current["status"] in ("completed", "failed"):
                        yield f"data: {json.dumps({'phase': 'end', 'status': current['status']})}\n\n"
                        break
        finally:
            # 清理队列
            with _task_queues_lock:
                if task_id in _task_queues:
                    try:
                        _task_queues[task_id].remove(q)
                    except ValueError:
                        pass
                    if not _task_queues[task_id]:
                        del _task_queues[task_id]

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ============================================================
# API: 列出所有任务
# ============================================================
@app.route("/api/tasks", methods=["GET"])
def get_all_tasks():
    tasks = list_tasks()
    return jsonify({"tasks": tasks})


# ============================================================
# API: 获取图标文件
# ============================================================
@app.route("/api/icon/file/<vendor>/<filename>", methods=["GET"])
def get_icon_file(vendor, filename):
    safe_vendor = vendor.lower().replace(" ", "_")
    icon_dir = os.path.join(LOCAL_STORAGE_DIR, safe_vendor)

    if os.path.exists(os.path.join(icon_dir, filename)):
        return send_from_directory(icon_dir, filename)

    # 尝试从 Azure 读取
    data = read_icon_file(vendor, filename)
    if data:
        import tempfile
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(filename)[1])
        tmp.write(data)
        tmp.close()
        return send_file(tmp.name)

    return jsonify({"error": "文件不存在"}), 404


# ============================================================
# API: 获取图标 Base64 Data URI
# ============================================================
@app.route("/api/icon/base64/<vendor>/<filename>", methods=["GET"])
def get_icon_base64(vendor, filename):
    import base64
    safe_vendor = vendor.lower().replace(" ", "_")
    icon_dir = os.path.join(LOCAL_STORAGE_DIR, safe_vendor)
    local_path = os.path.join(icon_dir, filename)

    img_bytes = None
    if os.path.exists(local_path):
        with open(local_path, "rb") as f:
            img_bytes = f.read()
    else:
        img_bytes = read_icon_file(vendor, filename)

    if not img_bytes:
        return jsonify({"error": "文件不存在"}), 404

    ext = os.path.splitext(filename)[1].lower()
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".ico": "image/x-icon",
        ".svg": "image/svg+xml",
    }
    mime = mime_map.get(ext, "image/png")
    b64 = base64.b64encode(img_bytes).decode("ascii")
    data_uri = f"data:{mime};base64,{b64}"

    return jsonify({
        "data_uri": data_uri,
        "mime": mime,
        "size": len(img_bytes),
        "html": f'<img src="{data_uri}" alt="{vendor}" />',
        "markdown": f"![{vendor}]({data_uri})",
    })


# ============================================================
# API: 列出所有已收集的厂商
# ============================================================
@app.route("/api/vendors", methods=["GET"])
def list_vendors():
    from icon_module.storage import _load_db, LOCAL_DB_PATH
    db = _load_db(LOCAL_DB_PATH)
    vendors = []
    for key, meta in db.items():
        vendors.append({
            "name": key,
            "domain": meta.get("domain"),
            "icon_count": len(meta.get("icons", [])),
            "updated_at": meta.get("updated_at", ""),
        })
    return jsonify({"vendors": vendors})


# ============================================================
# 健康检查
# ============================================================
@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "iconscout", "timestamp": datetime.now().isoformat()})


# ============================================================
# 启动
# ============================================================
if __name__ == "__main__":
    # 确保数据目录存在
    os.makedirs(os.path.join(os.path.dirname(__file__), "data", "icons"), exist_ok=True)
    app.run(host=SERVICE_HOST, port=SERVICE_PORT, debug=DEBUG_MODE)
