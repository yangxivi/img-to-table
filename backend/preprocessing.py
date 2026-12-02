"""针对翻拍屏幕 / 拍摄单据的几何与画质预处理。

关键思路：照片中的显示器边框或表格边框是同一平面上的四边形，
检测该四边形后做透视变换，可以把倾斜的表格拉正，这是达到高识别率的前提。
"""
from __future__ import annotations

import cv2
import numpy as np

MAX_INPUT_SIDE = 2400
WARP_MIN_SIDE = 1500
MAX_OUTPUT_SIDE = 3200


class PreprocessError(ValueError):
    pass


def _decode(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise PreprocessError("无法解码图片，请确认文件为 JPG / PNG / BMP / WEBP 格式")
    return img


def _limit_side(img: np.ndarray, limit: int) -> np.ndarray:
    height, width = img.shape[:2]
    if max(height, width) <= limit:
        return img
    scale = limit / max(height, width)
    return cv2.resize(img, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)


def _order_points(pts: np.ndarray) -> np.ndarray:
    """把四点按 左上、右上、右下、左下 排序。"""
    points = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    ordered = np.zeros((4, 2), dtype=np.float32)
    sums = points.sum(axis=1)
    ordered[0] = points[np.argmin(sums)]
    ordered[2] = points[np.argmax(sums)]
    diffs = points[:, 0] - points[:, 1]
    ordered[1] = points[np.argmax(diffs)]
    ordered[3] = points[np.argmin(diffs)]
    return ordered


def _largest_quad(gray: np.ndarray) -> np.ndarray | None:
    height, width = gray.shape[:2]
    edges = cv2.Canny(gray, 50, 150)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best: np.ndarray | None = None
    best_area = 0.0
    for contour in contours:
        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            continue
        approx = cv2.approxPolyDP(contour, 0.022 * perimeter, True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        area = abs(cv2.contourArea(approx))
        if area < 0.12 * width * height or area > 0.995 * width * height:
            continue
        quad = _order_points(approx)
        sides = [
            np.linalg.norm(quad[(i + 1) % 4] - quad[i]) for i in range(4)
        ]
        if min(sides) < 0.16 * max(sides):
            continue
        if area > best_area:
            best_area = area
            best = quad
    return best


def _expand_quad(quad: np.ndarray, img_shape: tuple[int, ...]) -> np.ndarray:
    """把检测到的四边形向外扩展，防止紧贴图边的首行/末行被透视变换裁掉。

    实测教训：样图首行(序号25、型号 DZ14251330153)紧贴表格顶边，
    四边形顶边落在该行中部，导致该行被裁。向上扩展 6% 高度即可完整包含。
    """
    height, width = img_shape[:2]
    expanded = np.asarray(quad, dtype=np.float32).copy()
    margin_y = height * 0.06
    margin_x = width * 0.015
    top_y = min(expanded[0][1], expanded[1][1]) - margin_y
    bottom_y = max(expanded[2][1], expanded[3][1]) + margin_y * 0.5
    left_x = min(expanded[0][0], expanded[3][0]) - margin_x
    right_x = max(expanded[1][0], expanded[2][0]) + margin_x
    expanded[0][0], expanded[0][1] = left_x, top_y
    expanded[1][0], expanded[1][1] = right_x, top_y
    expanded[2][0], expanded[2][1] = right_x, bottom_y
    expanded[3][0], expanded[3][1] = left_x, bottom_y
    return expanded


def _warp(img: np.ndarray, quad: np.ndarray) -> np.ndarray:
    top_left, top_right, bottom_right, bottom_left = quad
    width_top = np.linalg.norm(top_right - top_left)
    width_bottom = np.linalg.norm(bottom_right - bottom_left)
    height_left = np.linalg.norm(bottom_left - top_left)
    height_right = np.linalg.norm(bottom_right - top_right)
    out_w = int(max(width_top, width_bottom))
    out_h = int(max(height_left, height_right))
    if out_w < 10 or out_h < 10:
        raise PreprocessError("检测到的表格区域过小")

    scale = max(1.0, WARP_MIN_SIDE / min(out_w, out_h))
    out_w = min(MAX_OUTPUT_SIDE, int(out_w * scale))
    out_h = min(MAX_OUTPUT_SIDE, int(out_h * scale))
    dst = np.array(
        [[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]],
        dtype=np.float32,
    )
    matrix = cv2.getPerspectiveTransform(quad, dst)
    return cv2.warpPerspective(img, matrix, (out_w, out_h), flags=cv2.INTER_CUBIC)


def _deskew(img: np.ndarray) -> tuple[np.ndarray, float]:
    """四边形检测失败时的兜底：基于霍夫直线估计倾角并旋转。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 60, 160)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 180, threshold=120, minLineLength=180, maxLineGap=15
    )
    angles: list[float] = []
    if lines is not None:
        # HoughLinesP 返回形状随图像特征变化：可能是 (N,1,4)，也可能是 (N,4)
        # 或一维 (4,)。统一重塑为 (N,4)，避免解包标量导致 TypeError。
        segments = np.asarray(lines, dtype=np.float32).reshape(-1, 4)
        for x1, y1, x2, y2 in segments:
            dx, dy = x2 - x1, y2 - y1
            if abs(dx) < 1:
                continue
            angle = float(np.degrees(np.arctan2(dy, dx)))
            if abs(angle) < 18:
                angles.append(angle)
            elif 72 < abs(angle) < 108:
                angles.append(angle - 90 * np.sign(angle))
    if not angles:
        return img, 0.0
    angle = float(np.median(angles))
    if abs(angle) < 0.3:
        return img, angle

    height, width = img.shape[:2]
    center = (width / 2, height / 2)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    cos_value, sin_value = abs(matrix[0, 0]), abs(matrix[0, 1])
    new_w = int(height * sin_value + width * cos_value)
    new_h = int(height * cos_value + width * sin_value)
    matrix[0, 2] += new_w / 2 - center[0]
    matrix[1, 2] += new_h / 2 - center[1]
    rotated = cv2.warpAffine(
        img, matrix, (new_w, new_h), flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return rotated, angle


def _enhance(img: np.ndarray, mode: str) -> np.ndarray:
    """增强对比度并保持灰度。

    实测：对翻拍屏幕的照片做自适应二值化会把细笔画打成断点，
    反而降低 OCR 识别率，因此「强力」模式只加强对比度与锐化，不二值化。
    """
    if mode == "off":
        return img
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    clip_limit = 3.0 if mode == "strong" else 2.2
    gray = cv2.medianBlur(gray, 3) if mode == "strong" else gray
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8)).apply(gray)
    blurred = cv2.GaussianBlur(clahe, (0, 0), 1.0)
    strength = 2.0 if mode == "strong" else 1.7
    return cv2.addWeighted(clahe, strength, blurred, 1.0 - strength, 0)


def preprocess(data: bytes, mode: str = "auto") -> tuple[bytes, dict]:
    """返回 (处理后 JPEG 字节, 预处理元信息)。mode: auto / strong / off。"""
    if mode not in {"auto", "strong", "off"}:
        raise PreprocessError("不支持的预处理模式")
    img = _limit_side(_decode(data), MAX_INPUT_SIDE)
    original_size = [int(img.shape[1]), int(img.shape[0])]
    steps: list[str] = []
    angle = 0.0

    quad = None if mode == "off" else _largest_quad(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    if quad is not None:
        expanded = _expand_quad(quad, img.shape)
        warped = _warp(img, expanded)
        steps.append("透视校正(含边缘扩展)")
    else:
        warped, angle = _deskew(img)
        steps.append("倾斜校正" if abs(angle) > 0.3 else "未检测到明显倾斜")

    output = _limit_side(warped, MAX_OUTPUT_SIDE)
    output = _enhance(output, mode)
    steps.append("对比度增强" if mode != "off" else "跳过增强")
    success, buffer = cv2.imencode(".jpg", output, [int(cv2.IMWRITE_JPEG_QUALITY), 94])
    if not success:
        raise PreprocessError("预处理后图片编码失败")
    return buffer.tobytes(), {
        "steps": steps,
        "deskew_angle": round(angle, 2),
        "original_size": original_size,
        "processed_size": [int(output.shape[1]), int(output.shape[0])],
        "perspective_applied": quad is not None,
    }
