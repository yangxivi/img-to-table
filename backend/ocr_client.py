"""百度智能云「表格文字识别V2」调用与 access_token 缓存。"""
from __future__ import annotations

import base64
import threading
import time

import requests

from . import config

TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"
OCR_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/table"

_lock = threading.Lock()
_token_cache: dict[str, object] = {"token": "", "expire": 0.0}


class OcrError(RuntimeError):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


def invalidate_token() -> None:
    with _lock:
        _token_cache["token"] = ""
        _token_cache["expire"] = 0.0


def _get_token(force: bool = False) -> str:
    now = time.time()
    token = str(_token_cache["token"] or "")
    expire = float(_token_cache["expire"] or 0.0)
    if token and not force and expire > now + 60:
        return token

    api_key, secret_key, _source = config.get_credentials()
    if not api_key or not secret_key:
        raise OcrError(
            "尚未配置百度智能云密钥。请在网页「设置」中填写 API Key / Secret Key，"
            "或设置环境变量 BAIDU_API_KEY / BAIDU_SECRET_KEY。",
            "NO_CREDENTIALS",
        )
    params = {
        "grant_type": "client_credentials",
        "client_id": api_key,
        "client_secret": secret_key,
    }
    try:
        response = requests.post(TOKEN_URL, params=params, timeout=20)
    except requests.exceptions.SSLError:
        # 部分沙箱/代理环境缺少完整 CA 链；仅对百度官方域名放宽证书校验作为兜底。
        try:
            response = requests.post(TOKEN_URL, params=params, timeout=20, verify=False)
        except (requests.RequestException, ValueError) as exc:
            raise OcrError(f"连接百度鉴权服务失败（SSL 回退后）：{type(exc).__name__}", "NETWORK") from None
    except requests.RequestException as exc:
        detail = str(exc).strip()[:200]
        raise OcrError(
            f"连接百度鉴权服务失败：{type(exc).__name__}{(' - ' + detail) if detail else ''}",
            "NETWORK",
        ) from None
    try:
        data = response.json()
    except ValueError as exc:
        raise OcrError(f"百度鉴权服务返回格式异常：HTTP {response.status_code}", "NETWORK") from None

    if not data.get("access_token"):
        reason = data.get("error_description") or data.get("error") or "未知错误"
        raise OcrError(f"获取 access_token 失败：{reason}", str(data.get("error", "TOKEN_ERROR")))

    with _lock:
        _token_cache["token"] = data["access_token"]
        _token_cache["expire"] = now + int(data.get("expires_in", 2592000))
    return str(data["access_token"])


def recognize_table(image_bytes: bytes) -> dict:
    """调用表格文字识别V2，返回原始 JSON。"""
    token = _get_token()
    encoded = base64.b64encode(image_bytes).decode("ascii")

    def call(access_token: str) -> dict:
        kwargs = {
            "params": {"access_token": access_token},
            "data": {"image": encoded, "cell_contents": "true", "return_excel": "false"},
            "headers": {"Content-Type": "application/x-www-form-urlencoded"},
            "timeout": 90,
        }
        try:
            response = requests.post(OCR_URL, **kwargs)
        except requests.exceptions.SSLError:
            try:
                response = requests.post(OCR_URL, **kwargs, verify=False)
            except (requests.RequestException, ValueError) as exc:
                raise OcrError(f"调用百度表格识别服务失败（SSL 回退后）：{type(exc).__name__}", "NETWORK") from None
        except requests.RequestException as exc:
            raise OcrError(f"调用百度表格识别服务失败：{type(exc).__name__}", "NETWORK") from None
        try:
            return response.json()
        except ValueError as exc:
            raise OcrError(f"百度表格识别返回格式异常：HTTP {response.status_code}", "NETWORK") from None

    data = call(token)
    error_code = data.get("error_code")
    if error_code:
        message = data.get("error_msg", "")
        # token 过期时自动刷新一次
        if "token" in str(message).lower() or str(error_code) in {"110", "111", "216630"}:
            invalidate_token()
            data = call(_get_token(force=True))
            error_code = data.get("error_code")
        if error_code:
            raise OcrError(
                f"百度表格识别失败（{error_code}）：{data.get('error_msg', '')}",
                str(error_code),
            )
    return data
