"""云端沙箱启动入口：读取 PORT 环境变量并启动服务。

沙箱按 argv 分词执行命令，不对 $PORT 做 shell 展开，
因此在 Python 内部读取 PORT，避免 `--port $PORT` 参数缺失。
"""
from __future__ import annotations

import os

import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    uvicorn.run(
        "backend.app:app",
        host="0.0.0.0",
        port=port,
        log_level="info",
    )
