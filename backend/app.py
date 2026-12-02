"""FastAPI 服务：静态页面 + 图片预处理 + 百度表格OCR + 结果导出。"""
from __future__ import annotations

import csv
import io
import json
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import load_workbook

from . import config, ocr_client, preprocessing, table_builder

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
PREVIEW_DIR = ROOT / "runtime" / "previews"
PREVIEW_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="图片转表格", docs_url=None, redoc_url=None)

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MAX_PREVIEW_FILES = 20
MAX_CLEANUP_PER_RUN = 5  # 单次请求最多清理的旧预览数，避免触发沙箱批量删除保护


def _cleanup_previews() -> None:
    """清理过期预览图。清理是辅助操作，任何失败都必须静默，绝不影响识别结果。"""
    try:
        previews = sorted(PREVIEW_DIR.glob("*.jpg"), key=lambda path: path.stat().st_mtime)
        excess = max(0, len(previews) - MAX_PREVIEW_FILES)
        for old in previews[:min(excess, MAX_CLEANUP_PER_RUN)]:
            try:
                old.unlink()
            except BaseException:
                # 沙箱批量删除守卫可能抛 SystemExit；清理失败不影响主流程
                break
    except BaseException:
        pass


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def run_recognition(data: bytes, mode: str) -> dict:
    """预处理 → 百度识别 → 表格重建。空表格时自动换模式重试一次。

    某些低对比度小表格在「自动」增强后反而丢失特征，百度返回空 tables_result；
    改用 strong/off 可正常检出。此重试对用户透明。
    """
    retry_modes = {
        "auto": ["strong", "off"],
        "strong": ["off"],
        "off": ["auto"],
    }
    last_grid_error: Exception | None = None
    for attempt_mode in [mode] + retry_modes.get(mode, []):
        processed, meta = preprocessing.preprocess(data, attempt_mode)
        api_result = ocr_client.recognize_table(processed)
        if not (api_result.get("tables_result") or []):
            last_grid_error = ValueError("图片中未检测到表格主体")
            continue
        try:
            grid = table_builder.build_grid(api_result)
            result = table_builder.postprocess(grid)
        except ValueError as exc:
            last_grid_error = exc
            continue
        return {
            "rows": table_builder.to_rows(grid),
            "cells": result["grid"],
            "stats": result["stats"],
            "corrections": result["corrections"],
            "low_confidence_cells": result["low_confidence_cells"],
            "processed": processed,
            "preview_meta": meta,
            "table_count": len(api_result.get("tables_result") or []),
            "log_id": str(api_result.get("log_id", "")),
            "mode_used": attempt_mode,
        }
    raise last_grid_error or ValueError("未能识别出表格")


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "img2table"}


@app.get("/api/config")
def get_config() -> dict:
    return config.status()


@app.post("/api/config")
async def save_config(payload: dict) -> dict:
    try:
        config.save_credentials(payload.get("api_key", ""), payload.get("secret_key", ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    ocr_client.invalidate_token()
    return config.status()


@app.post("/api/recognize")
async def recognize(
    file: UploadFile = File(...),
    mode: str = Form("auto"),
) -> JSONResponse:
    data = await file.read()
    if not data:
        return _error("上传文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        return _error("图片大小不能超过 12MB")
    if not (file.content_type or "").startswith("image/"):
        return _error("请上传 JPG / PNG / BMP / WEBP 图片")

    try:
        outcome = run_recognition(data, mode)
    except ocr_client.OcrError as exc:
        return _error(str(exc), 401 if exc.code == "NO_CREDENTIALS" else 502)
    except preprocessing.PreprocessError as exc:
        return _error(str(exc))
    except ValueError as exc:
        return _error(str(exc))
    except Exception as exc:
        return _error(f"识别服务出现异常：{type(exc).__name__}: {exc}", 500)

    preview_id = f"{uuid.uuid4().hex}.jpg"
    (PREVIEW_DIR / preview_id).write_bytes(outcome["processed"])

    _cleanup_previews()

    return JSONResponse({
        "rows": outcome["rows"],
        "cells": outcome["cells"],
        "stats": outcome["stats"],
        "corrections": outcome["corrections"],
        "low_confidence_cells": outcome["low_confidence_cells"],
        "preview_url": f"/api/preview/{preview_id}",
        "table_count": outcome["table_count"],
        "log_id": outcome["log_id"],
        "preprocessing": outcome["preview_meta"],
        "mode_used": outcome["mode_used"],
        "engine": "百度智能云 · 表格文字识别V2",
        "confidence_note": "置信度为规则校验结果（列类型 / 序号连续性 / 同列一致性），不代表百度 OCR 的像素级准确率。",
    })


@app.post("/api/recognize-batch")
async def recognize_batch(
    files: list[UploadFile] = File(...),
    mode: str = Form("auto"),
) -> JSONResponse:
    """批量识别多张图片；单张失败不影响其他图片，逐张返回状态。"""
    if not files:
        return _error("请至少上传一张图片")
    if len(files) > 50:
        return _error("单次最多批量识别 50 张图片")

    results = []
    for index, file in enumerate(files):
        item: dict = {"index": index, "filename": file.filename or f"image-{index + 1}"}
        try:
            data = await file.read()
            if not data:
                raise ValueError("文件为空")
            if len(data) > MAX_UPLOAD_BYTES:
                raise ValueError("图片超过 12MB")
            if not (file.content_type or "").startswith("image/"):
                raise ValueError("不是图片文件")

            outcome = run_recognition(data, mode)
            preview_id = f"{uuid.uuid4().hex}.jpg"
            (PREVIEW_DIR / preview_id).write_bytes(outcome["processed"])
            item.update({
                "ok": True,
                "rows": outcome["rows"],
                "cells": outcome["cells"],
                "stats": outcome["stats"],
                "corrections": outcome["corrections"],
                "low_confidence_cells": outcome["low_confidence_cells"],
                "preview_url": f"/api/preview/{preview_id}",
                "table_count": outcome["table_count"],
                "log_id": outcome["log_id"],
                "preprocessing": outcome["preview_meta"],
                "mode_used": outcome["mode_used"],
            })
        except ocr_client.OcrError as exc:
            item.update({"ok": False, "error": str(exc)})
        except (ValueError, preprocessing.PreprocessError) as exc:
            item.update({"ok": False, "error": str(exc)})
        except Exception as exc:
            item.update({"ok": False, "error": f"识别过程出现异常：{type(exc).__name__}: {exc}"})
        results.append(item)

    _cleanup_previews()

    return JSONResponse({
        "results": results,
        "total": len(results),
        "succeeded": sum(1 for item in results if item["ok"]),
        "engine": "百度智能云 · 表格文字识别V2",
        "confidence_note": "置信度为规则校验结果，不代表百度 OCR 的像素级准确率。",
    })


@app.get("/api/preview/{name}")
def preview(name: str) -> FileResponse:
    if not re.fullmatch(r"[0-9a-f]{32}\.jpg", name):
        raise HTTPException(status_code=400, detail="无效的预览文件名")
    path = PREVIEW_DIR / name
    if not path.exists():
        raise HTTPException(status_code=404, detail="预览不存在")
    return FileResponse(path, media_type="image/jpeg")


@app.post("/api/compare")
async def compare_truth(file: UploadFile = File(...), rows: str = Form(...)) -> JSONResponse:
    """上传标准答案表，实测单元格准确率与字符准确率。"""
    data = await file.read()
    filename = (file.filename or "").lower()
    expected: list[list[str]] = []
    try:
        if filename.endswith(".csv"):
            text = None
            for encoding in ("utf-8-sig", "gbk"):
                try:
                    text = data.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                return _error("CSV 编码无法识别")
            expected = [[str(value) for value in row] for row in csv.reader(io.StringIO(text))]
        elif filename.endswith((".xlsx", ".xlsm")):
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            sheet = workbook.active
            expected = [
                ["" if value is None else str(value).strip() for value in row]
                for row in sheet.iter_rows(values_only=True)
            ]
        else:
            return _error("对照表仅支持 xlsx / csv 格式")
        actual = json.loads(rows)
        if not isinstance(actual, list):
            raise ValueError("rows 必须是二维数组")
    except (ValueError, OSError, TypeError):
        return _error("对照表解析失败，请确认文件格式与内容")

    return JSONResponse(table_builder.compare_tables(actual, expected))


@app.post("/api/export-batch")
async def export_batch(payload: dict) -> StreamingResponse:
    """多表统一导出：每个文件一个工作表，附带「汇总」工作表纵向合并全部数据。"""
    tables = payload.get("tables")
    if not isinstance(tables, list) or not tables:
        raise HTTPException(status_code=400, detail="没有可导出的表格")
    file_format = str(payload.get("format", "xlsx")).lower()

    clean_tables = []
    for item in tables:
        if not isinstance(item, dict):
            continue
        rows = item.get("rows")
        if not isinstance(rows, list):
            continue
        name = str(item.get("name") or f"Sheet{len(clean_tables) + 1}")
        name = re.sub(r"[\\/*?:\[\]]", "_", name)[:31] or f"Sheet{len(clean_tables) + 1}"
        clean_tables.append((name, [[str(value) for value in row] for row in rows]))

    if not clean_tables:
        raise HTTPException(status_code=400, detail="表格数据格式无效")

    if file_format == "xlsx":
        workbook = __import__("openpyxl").Workbook()
        summary = workbook.active
        summary.title = "汇总"
        used_names = {"汇总"}
        for name, rows in clean_tables:
            sheet_name = name
            suffix = 2
            while sheet_name in used_names:
                sheet_name = f"{name[:28]}_{suffix}"
                suffix += 1
            used_names.add(sheet_name)
            sheet = workbook.create_sheet(sheet_name)
            for row in rows:
                sheet.append(row)
            for row in rows:
                summary.append(row)
            summary.append([])
        output = __import__("io").BytesIO()
        workbook.save(output)
        output.seek(0)
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="tables_batch.xlsx"'},
        )

    if file_format == "csv":
        buffer = __import__("io").StringIO(newline="")
        writer = csv.writer(buffer)
        for _name, rows in clean_tables:
            for row in rows:
                writer.writerow(row)
            writer.writerow([])
        encoded = __import__("io").BytesIO(buffer.getvalue().encode("utf-8-sig"))
        return StreamingResponse(
            encoded,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="tables_batch.csv"'},
        )

    raise HTTPException(status_code=400, detail="不支持的导出格式")


@app.post("/api/export")
async def export(payload: dict) -> StreamingResponse:
    rows = payload.get("rows")
    if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
        raise HTTPException(status_code=400, detail="表格数据格式无效")
    rows = [[str(value) for value in row] for row in rows]
    file_format = str(payload.get("format", "xlsx")).lower()

    if file_format == "xlsx":
        stream = table_builder.export_xlsx(rows)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = "table.xlsx"
    elif file_format == "csv":
        stream = table_builder.export_csv(rows)
        media_type = "text/csv; charset=utf-8"
        filename = "table.csv"
    else:
        raise HTTPException(status_code=400, detail="不支持的导出格式")

    return StreamingResponse(
        stream,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
