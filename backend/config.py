"""百度智能云凭据配置。密钥只保存在服务端，不返回给浏览器。"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_FILE = ROOT / "config" / "local.json"


def get_credentials() -> tuple[str, str, str | None]:
    """按 环境变量 -> 本地配置文件 的优先级读取凭据。"""
    api_key = os.environ.get("BAIDU_API_KEY", "").strip()
    secret_key = os.environ.get("BAIDU_SECRET_KEY", "").strip()
    if api_key and secret_key:
        return api_key, secret_key, "env"

    if LOCAL_FILE.exists():
        try:
            data = json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
            api_key = str(data.get("api_key", "")).strip()
            secret_key = str(data.get("secret_key", "")).strip()
            if api_key and secret_key:
                return api_key, secret_key, "local"
        except (OSError, ValueError, TypeError):
            pass
    return "", "", None


def status() -> dict:
    api_key, _secret_key, source = get_credentials()
    return {
        "configured": bool(api_key),
        "source": source,
        "hint": (
            "已通过环境变量配置" if source == "env"
            else "已在设置页配置" if source == "local"
            else "尚未配置百度智能云密钥"
        ),
    }


def save_credentials(api_key: str, secret_key: str) -> None:
    api_key = str(api_key or "").strip()
    secret_key = str(secret_key or "").strip()
    if not api_key or not secret_key:
        raise ValueError("API Key 和 Secret Key 均不能为空")
    if len(api_key) > 200 or len(secret_key) > 200:
        raise ValueError("密钥长度异常")
    LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_FILE.write_text(
        json.dumps({"api_key": api_key, "secret_key": secret_key}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(LOCAL_FILE, 0o600)
    except OSError:
        pass
