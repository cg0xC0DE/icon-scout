"""
IconScout Service - 双存储层（本地 + Azure Blob）
写：双写（本地 + Azure）
读：优先本地，本地没有读远端
"""

import os
import json
import hashlib
import logging
from datetime import datetime

from icon_module.config import (
    LOCAL_STORAGE_DIR,
    LOCAL_DB_PATH,
    TASK_DB_PATH,
    AZURE_CONTAINER_NAME,
    AZURE_ICON_PREFIX,
)

logger = logging.getLogger(__name__)

# ============================================================
# Azure 客户端（懒加载）
# ============================================================
_blob_service_client = None


def _get_blob_client():
    global _blob_service_client
    if _blob_service_client is not None:
        return _blob_service_client
    try:
        from azure.storage.blob import BlobServiceClient
        from icon_module.credentials import AZURE_STORAGE_CONNECTION_STRING
        if AZURE_STORAGE_CONNECTION_STRING and "YOUR_ACCOUNT" not in AZURE_STORAGE_CONNECTION_STRING:
            _blob_service_client = BlobServiceClient.from_connection_string(AZURE_STORAGE_CONNECTION_STRING)
            # 确保容器存在
            try:
                _blob_service_client.create_container(AZURE_CONTAINER_NAME)
            except Exception:
                pass  # 容器已存在
            logger.info("Azure Blob Storage 已连接")
        else:
            logger.warning("Azure 连接字符串未配置，仅使用本地存储")
            _blob_service_client = False
    except ImportError:
        logger.warning("azure-storage-blob 未安装，仅使用本地存储")
        _blob_service_client = False
    except Exception as e:
        logger.warning(f"Azure 连接失败: {e}，仅使用本地存储")
        _blob_service_client = False
    return _blob_service_client


# ============================================================
# 本地文件操作
# ============================================================
def _ensure_dirs():
    os.makedirs(LOCAL_STORAGE_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(LOCAL_DB_PATH), exist_ok=True)


def _load_db(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_db(path, data):
    _ensure_dirs()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ============================================================
# 图标文件存储
# ============================================================
def save_icon_file(vendor_name: str, image_bytes: bytes, ext: str, size_label: str) -> str:
    """
    双写图标文件。返回本地文件路径。
    """
    _ensure_dirs()
    safe_name = vendor_name.lower().replace(" ", "_")
    filename = f"{safe_name}_{size_label}.{ext}"
    local_path = os.path.join(LOCAL_STORAGE_DIR, safe_name, filename)
    os.makedirs(os.path.dirname(local_path), exist_ok=True)

    # 写本地
    with open(local_path, "wb") as f:
        f.write(image_bytes)
    logger.info(f"本地保存: {local_path}")

    # 写 Azure
    client = _get_blob_client()
    if client and client is not False:
        try:
            blob_name = f"{AZURE_ICON_PREFIX}{safe_name}/{filename}"
            blob_client = client.get_blob_client(container=AZURE_CONTAINER_NAME, blob=blob_name)
            blob_client.upload_blob(image_bytes, overwrite=True)
            logger.info(f"Azure 保存: {blob_name}")
        except Exception as e:
            logger.warning(f"Azure 写入失败: {e}")

    return local_path


def read_icon_file(vendor_name: str, filename: str) -> bytes | None:
    """
    优先读本地，本地没有读 Azure。
    """
    safe_name = vendor_name.lower().replace(" ", "_")
    local_path = os.path.join(LOCAL_STORAGE_DIR, safe_name, filename)

    # 优先本地
    if os.path.exists(local_path):
        with open(local_path, "rb") as f:
            return f.read()

    # 回退 Azure
    client = _get_blob_client()
    if client and client is not False:
        try:
            blob_name = f"{AZURE_ICON_PREFIX}{safe_name}/{filename}"
            blob_client = client.get_blob_client(container=AZURE_CONTAINER_NAME, blob=blob_name)
            data = blob_client.download_blob().readall()
            # 回写本地缓存
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "wb") as f:
                f.write(data)
            return data
        except Exception as e:
            logger.warning(f"Azure 读取失败: {e}")

    return None


# ============================================================
# 图标元数据 DB
# ============================================================
def get_icon_meta(vendor_name: str) -> dict | None:
    """读取图标元数据，优先本地，本地没有读 Azure。"""
    db = _load_db(LOCAL_DB_PATH)
    key = vendor_name.lower().strip()

    # 本地有
    if key in db:
        return db[key]

    # 尝试 Azure
    client = _get_blob_client()
    if client and client is not False:
        try:
            blob_name = f"{AZURE_ICON_PREFIX}icon_db.json"
            blob_client = client.get_blob_client(container=AZURE_CONTAINER_NAME, blob=blob_name)
            remote_data = json.loads(blob_client.download_blob().readall())
            if key in remote_data:
                # 回写本地
                db[key] = remote_data[key]
                _save_db(LOCAL_DB_PATH, db)
                return remote_data[key]
        except Exception:
            pass

    return None


def save_icon_meta(vendor_name: str, meta: dict):
    """双写图标元数据。"""
    key = vendor_name.lower().strip()
    meta["updated_at"] = datetime.now().isoformat()

    # 写本地
    db = _load_db(LOCAL_DB_PATH)
    db[key] = meta
    _save_db(LOCAL_DB_PATH, db)

    # 写 Azure
    client = _get_blob_client()
    if client and client is not False:
        try:
            blob_name = f"{AZURE_ICON_PREFIX}icon_db.json"
            blob_client = client.get_blob_client(container=AZURE_CONTAINER_NAME, blob=blob_name)
            # 合并远端数据
            try:
                remote_data = json.loads(blob_client.download_blob().readall())
            except Exception:
                remote_data = {}
            remote_data[key] = meta
            blob_client.upload_blob(
                json.dumps(remote_data, ensure_ascii=False, indent=2),
                overwrite=True,
            )
        except Exception as e:
            logger.warning(f"Azure 元数据写入失败: {e}")


# ============================================================
# 任务管理
# ============================================================
def create_task(vendor_name: str) -> str:
    """创建异步搜索任务，返回 task_id。"""
    task_id = hashlib.md5(f"{vendor_name}_{datetime.now().isoformat()}".encode()).hexdigest()[:12]
    tasks = _load_db(TASK_DB_PATH)
    tasks[task_id] = {
        "vendor": vendor_name,
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "result": None,
        "progress": [],
    }
    _save_db(TASK_DB_PATH, tasks)
    return task_id


def update_task(task_id: str, status: str, result: dict = None):
    tasks = _load_db(TASK_DB_PATH)
    if task_id in tasks:
        tasks[task_id]["status"] = status
        tasks[task_id]["updated_at"] = datetime.now().isoformat()
        if result:
            tasks[task_id]["result"] = result
        _save_db(TASK_DB_PATH, tasks)


def append_task_progress(task_id: str, step: dict):
    """追加一条进度信息到任务。"""
    tasks = _load_db(TASK_DB_PATH)
    if task_id in tasks:
        if "progress" not in tasks[task_id]:
            tasks[task_id]["progress"] = []
        step["timestamp"] = datetime.now().isoformat()
        tasks[task_id]["progress"].append(step)
        _save_db(TASK_DB_PATH, tasks)


def get_task(task_id: str) -> dict | None:
    tasks = _load_db(TASK_DB_PATH)
    return tasks.get(task_id)


def list_tasks() -> list[dict]:
    """列出所有任务（最新在前）。"""
    tasks = _load_db(TASK_DB_PATH)
    result = []
    for tid, t in tasks.items():
        result.append({"task_id": tid, **t})
    result.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return result
