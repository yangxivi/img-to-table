"""把百度表格识别结果重建为二维表格，并做列类型感知的后处理纠正。

注意：百度表格V2 不返回逐单元格识别置信度。本模块的 confidence 是
「规则校验置信度」（列类型/序号连续性/同列一致性），不是百度 OCR 的像素级概率，
界面上必须据此标注，避免把规则通过率误称为 OCR 准确率。
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from difflib import SequenceMatcher

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font


def _as_int(value) -> int:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _cell(value: str = "") -> dict:
    return {
        "value": value,
        "original": value,
        "confidence": 0.98,
        "corrected": False,
        "note": "",
    }


def build_grid(api_result: dict) -> list[list[dict]]:
    """从 tables_result 中选取主体表格并重建为二维单元格矩阵。"""
    tables = api_result.get("tables_result") or []
    if not tables:
        raise ValueError("图片中未检测到表格主体。请上传更清晰的图片，或选择「强力预处理」后重试。")
    table = max(tables, key=lambda item: len(item.get("body") or []))
    body = table.get("body") or []
    if not body:
        raise ValueError("检测到表格，但未识别出任何单元格内容。")

    max_row = max(_as_int(cell.get("row_end")) for cell in body) + 1
    max_col = max(_as_int(cell.get("col_end")) for cell in body) + 1
    if max_row > 500 or max_col > 100:
        raise ValueError("表格结构异常（行列数过大），请检查图片是否包含多个表格。")

    grid = [[_cell() for _ in range(max_col)] for _ in range(max_row)]
    for cell in body:
        row = _as_int(cell.get("row_start"))
        col = _as_int(cell.get("col_start"))
        text = str(cell.get("words") or "").strip()
        if not text:
            contents = cell.get("contents") or []
            text = " ".join(
                str(part.get("word") or "").strip() for part in contents
                if isinstance(part, dict) and part.get("word")
            )
        text = re.sub(r"\s+", " ", text).strip()
        if 0 <= row < max_row and 0 <= col < max_col and text:
            grid[row][col] = _cell(text)

    headers = [
        re.sub(r"\s+", " ", str(item.get("words") or "")).strip()
        for item in (table.get("header") or [])
    ]
    if any(headers):
        header_row = [_cell() for _ in range(max_col)]
        for index, text in enumerate(headers[:max_col]):
            if text:
                header_row[index] = _cell(text)
        grid.insert(0, header_row)

    footers = [
        re.sub(r"\s+", " ", str(item.get("words") or "")).strip()
        for item in (table.get("footer") or [])
    ]
    if any(footers):
        footer_row = [_cell() for _ in range(max_col)]
        for index, text in enumerate(footers[:max_col]):
            if text:
                footer_row[index] = _cell(text)
        grid.append(footer_row)

    grid = _drop_excel_row_numbers(grid)

    while grid and all(not cell["value"] for cell in grid[-1]):
        grid.pop()
    while grid and all(not row[-1]["value"] for row in grid):
        for row in grid:
            row.pop()
    return grid


def _drop_excel_row_numbers(grid: list[list[dict]]) -> list[list[dict]]:
    """剔除 Excel 左侧行号列：该列是从某个较大数(如266)开始连续递增的纯数字，
    而紧邻其后的业务序号列从 25 开始。两者同时出现时删除前者。"""
    if len(grid[0]) < 2:
        return grid
    for col in range(len(grid[0]) - 1):
        current = [row[col]["value"] for row in grid]
        following = [row[col + 1]["value"] for row in grid]
        current_nums = [int(v) for v in current if _is_int(v)]
        following_nums = [int(v) for v in following if _is_int(v)]
        if len(current_nums) < 3 or len(following_nums) < 3:
            continue
        def mostly_consecutive(numbers: list[int]) -> bool:
            if len(numbers) < 3:
                return False
            steps = [numbers[i + 1] - numbers[i] for i in range(len(numbers) - 1)]
            return sum(1 for step in steps if step == 1) >= 0.85 * len(steps)

        current_ok = mostly_consecutive(current_nums)
        following_ok = mostly_consecutive(following_nums)
        if (current_ok and following_ok
                and current_nums[0] > following_nums[0] + 50
                and len(current_nums) >= 0.8 * sum(1 for v in current if v)):
            for row in grid:
                row.pop(col)
            return grid
    return grid


_NUMERIC_CONFUSION = str.maketrans({
    "O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "B": "8", "Z": "2",
})
_CODE_CONFUSION = str.maketrans({"O": "0", "I": "1", "l": "1"})


def _clean(value: str) -> str:
    return re.sub(r"[\u200b-\u200f\ufeff]", "", str(value)).strip()


def _is_int(value: str) -> bool:
    return bool(re.fullmatch(r"-?\d+", value or ""))


def _edit_distance(left: str, right: str) -> int:
    if left == right:
        return 0
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, char_left in enumerate(left, 1):
        current = [i]
        for j, char_right in enumerate(right, 1):
            current.append(min(
                current[j - 1] + 1,
                previous[j] + 1,
                previous[j - 1] + (char_left != char_right),
            ))
        previous = current
    return previous[-1]


def _apply_correction(
    grid: list[list[dict]], row: int, col: int,
    new_value: str, reason: str, corrections: list[dict],
) -> None:
    cell = grid[row][col]
    old_value = cell["value"]
    if old_value == new_value:
        return
    if not cell["corrected"]:
        cell["original"] = old_value
    cell["value"] = new_value
    cell["corrected"] = True
    cell["note"] = reason
    cell["confidence"] = 0.88
    corrections.append({
        "row": row, "col": col,
        "from": old_value, "to": new_value, "reason": reason,
    })


def _fill_missing_first_row(
    grid: list[list[dict]], corrections: list[dict],
) -> None:
    """补全首行被裁切的单元格。

    依据：业务序号列通常从某个小整数开始连续递增（25,26,27...），
    型号列通常共享前缀且末尾序号连续（DZ14251330153, ...154）。
    仅当第 0 行为空、且后续至少 3 行呈现明确规律时才补全，避免误补。
    """
    if len(grid) < 4 or not grid[0]:
        return
    for col in range(len(grid[0])):
        if grid[0][col]["value"]:
            continue
        following = [grid[row][col]["value"] for row in range(1, min(len(grid), 8))]
        following = [value for value in following if value]
        if len(following) < 3:
            continue

        if all(_is_int(value) for value in following):
            numbers = [int(value) for value in following]
            if all(numbers[i + 1] == numbers[i] + 1 for i in range(len(numbers) - 1)):
                inferred = str(numbers[0] - 1)
                _apply_correction(grid, 0, col, inferred, "首行序号规律补全", corrections)
            continue

        # 型号列：取前 3 行判断。公共字母前缀相同 + 去掉前缀后的尾部为纯数字，
        # 且数字严格递增（步长相同）时，按该步长向前推断首行。
        first = following[0]
        alpha_prefix = re.match(r"^[A-Za-z]+", first)
        if not alpha_prefix:
            continue
        prefix = alpha_prefix.group(0)
        sample_group = following[:3]
        tails = [value[len(prefix):] for value in sample_group]
        if not all(tail.isdigit() for tail in tails):
            continue
        numbers = [int(tail) for tail in tails]
        steps = [numbers[i + 1] - numbers[i] for i in range(len(numbers) - 1)]
        if len(set(steps)) == 1 and steps[0] > 0:
            inferred = prefix + str(numbers[0] - steps[0]).zfill(len(tails[0]))
            _apply_correction(grid, 0, col, inferred, "首行型号规律补全", corrections)


def postprocess(grid: list[list[dict]]) -> dict:
    """执行列类型纠正，返回统计信息与纠正明细。"""
    row_count = len(grid)
    col_count = len(grid[0]) if row_count else 0
    corrections: list[dict] = []

    for row in grid:
        for cell in row:
            cell["value"] = _clean(cell["value"])
            cell["original"] = _clean(cell["original"])

    for col in range(col_count):
        values = [grid[row][col]["value"] for row in range(row_count)]
        nonempty = [value for value in values if value]
        if not nonempty:
            continue

        digit_ratio = sum(_is_int(value) for value in nonempty) / len(nonempty)
        code_ratio = sum(
            bool(re.fullmatch(r"[A-Za-z0-9OIl]+", value.replace(" ", "")))
            for value in nonempty
        ) / len(nonempty)
        has_letter = sum(bool(re.search(r"[A-Za-z]", value)) for value in nonempty) / len(nonempty)

        if digit_ratio >= 0.8:
            for row, value in enumerate(values):
                if not value:
                    continue
                fixed = value.translate(_NUMERIC_CONFUSION)
                if fixed != value:
                    _apply_correction(grid, row, col, fixed, "数字列形近字纠正", corrections)
        elif code_ratio >= 0.8 and has_letter >= 0.3:
            for row, value in enumerate(values):
                if not value:
                    continue
                fixed = value.replace(" ", "").upper().translate(_CODE_CONFUSION)
                if fixed != value:
                    _apply_correction(grid, row, col, fixed, "编码列规范化", corrections)

        integers = [int(value) if _is_int(value) else None for value in values]
        present = [(row, number) for row, number in enumerate(integers) if number is not None]
        if len(present) >= 5:
            consecutive = sum(
                1 for index in range(1, len(present))
                if present[index][1] == present[index - 1][1] + 1
            )
            if consecutive / (len(present) - 1) >= 0.7:
                for index in range(1, len(present) - 1):
                    row, number = present[index]
                    previous = present[index - 1][1]
                    following = present[index + 1][1]
                    expected = previous + 1
                    if (following == previous + 2 and number != expected
                            and _edit_distance(str(number), str(expected)) <= 1):
                        _apply_correction(grid, row, col, str(expected), "序号连续性纠正", corrections)

        counter = Counter(nonempty)
        majority, majority_count = counter.most_common(1)[0]
        if len(majority) >= 3 and majority_count >= max(2, int(0.5 * len(nonempty))):
            for row, value in enumerate(values):
                if not value or value == majority or len(value) != len(majority):
                    continue
                distance = _edit_distance(value, majority)
                similarity = SequenceMatcher(None, value, majority).ratio()
                if (distance <= 2 and similarity >= 0.72) or (distance <= 1 and similarity >= 0.6):
                    _apply_correction(grid, row, col, majority, "同列高频值一致性纠正", corrections)

    _fill_missing_first_row(grid, corrections)

    filled_count = 0
    high_confidence = 0
    low_confidence: list[dict] = []
    for row in range(row_count):
        for col in range(col_count):
            cell = grid[row][col]
            value = cell["value"]
            if not value:
                cell["confidence"] = None
                continue
            filled_count += 1
            confidence = 0.88 if cell["corrected"] else 0.98
            if not cell["corrected"]:
                if len(value) == 1 and not _is_int(value):
                    confidence = min(confidence, 0.85)
                if re.fullmatch(r"[A-Za-z0-9 ]+", value) and " " in value:
                    confidence = min(confidence, 0.90)
                if re.search(r"[<>{}|\\]", value):
                    confidence = min(confidence, 0.80)
            cell["confidence"] = round(confidence, 2)
            if confidence >= 0.95:
                high_confidence += 1
            if confidence < 0.95:
                low_confidence.append({
                    "row": row, "col": col, "value": value,
                    "confidence": confidence, "note": cell["note"],
                })

    return {
        "grid": grid,
        "stats": {
            "cells": row_count * col_count,
            "filled": filled_count,
            "high_confidence": high_confidence,
            "rule_pass_rate": round(high_confidence / filled_count, 4) if filled_count else 0.0,
            "corrections": len(corrections),
            "low_confidence": len(low_confidence),
            "rows": row_count,
            "cols": col_count,
        },
        "corrections": corrections,
        "low_confidence_cells": low_confidence,
    }


def to_rows(grid: list[list[dict]]) -> list[list[str]]:
    return [[cell["value"] for cell in row] for row in grid]


def compare_tables(actual: list[list[str]], expected: list[list[str]]) -> dict:
    """按行列位置对照标准答案，计算单元格准确率与字符准确率。"""
    row_count = max(len(actual), len(expected))
    col_count = max(
        max((len(row) for row in actual), default=0),
        max((len(row) for row in expected), default=0),
    )
    exact = 0
    comparable = 0
    char_total = 0
    char_matched = 0
    mismatches: list[dict] = []

    for row in range(row_count):
        actual_row = actual[row] if row < len(actual) else []
        expected_row = expected[row] if row < len(expected) else []
        for col in range(col_count):
            truth = str(expected_row[col]).strip() if col < len(expected_row) else ""
            if not truth:
                continue
            value = str(actual_row[col]).strip() if col < len(actual_row) else ""
            comparable += 1
            char_total += len(truth)
            if value == truth:
                exact += 1
                char_matched += len(truth)
            else:
                distance = _edit_distance(value, truth)
                char_matched += max(0, len(truth) - distance)
                if len(mismatches) < 100:
                    mismatches.append({
                        "row": row, "col": col,
                        "actual": value, "expected": truth,
                    })

    cell_accuracy = exact / comparable if comparable else 0.0
    char_accuracy = char_matched / char_total if char_total else 0.0
    return {
        "comparable": comparable,
        "exact": exact,
        "cell_accuracy": round(cell_accuracy, 4),
        "char_accuracy": round(char_accuracy, 4),
        "target_met": cell_accuracy >= 0.95,
        "mismatches": mismatches,
    }


def export_xlsx(rows: list[list[str]]) -> io.BytesIO:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    for row in rows:
        sheet.append([str(value) for value in row])
    for column_cells in sheet.columns:
        letter = column_cells[0].column_letter
        longest = max((len(str(cell.value or "")) for cell in column_cells), default=8)
        sheet.column_dimensions[letter].width = min(max(longest + 2, 10), 60)
    for row in sheet.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="center", wrap_text=False)
            cell.font = Font(name="Microsoft YaHei", size=10)
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


def export_csv(rows: list[list[str]]) -> io.BytesIO:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    for row in rows:
        writer.writerow([str(value) for value in row])
    return io.BytesIO(output.getvalue().encode("utf-8-sig"))
