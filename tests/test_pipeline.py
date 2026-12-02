"""离线验证：不调用百度接口，直接验证表格重建与后处理逻辑。"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import table_builder  # noqa: E402


COMPANY = "西安第三力复合材科技有限公司"


def sample_api_result() -> dict:
    """模拟样图的 22 行 6 列识别结果，并注入几处典型 OCR 错误。"""
    body = []
    codes = [
        "DZ14251330153", "DZ14251330154", "DZ14251330155", "DZ14251330156",
        "DZ14251870011", "DZ14251870026", "DZ14251870027", "DZ14251870029",
        "DZ152215213225", "DZ15221105126", "DZ16225110582", "DZ1425123001CK",
        "DZ1425123001CK", "DZ1425124001CK", "DZ1425124001CK", "DZ14251240015CK",
        "DZ14251330187CK", "DZ14251330188CK", "DZ14251870026CK", "DZ14251870027CK",
        "DZ14251870361CK", "DZ14251870361CK",
    ]
    names = [
        "左车门下装饰外板", "左车门下装饰外板", "左车门下装饰内板", "右车门下装饰内板",
        "规定螺栓", "左阅读灯", "右侧导流板", "左侧导流板带进气口",
        "左前翼子板/M600/平底/长款", "右前翼子板/M600/平底/长款", "前面罩本体/低配",
        "右前螺母座/JIN", "左后翼子板/前工装用", "驾驶室部分支撑本体", "驾驶室部分支撑本体",
        "大灯锥桶口", "大灯锥桶口/黑色", "左车门下装饰板总成/黑色", "右车门下装饰板总成/黑色",
        "左阅读灯总成", "右侧导流板", "顶导水槽/顶前空调",
    ]
    quantities = [
        "100", "100", "100", "100", "84", "4", "84", "80",
        "1", "1", "6", "47", "47", "40", "40", "434", "142", "40", "40", "19", "19", "19",
    ]
    for index in range(22):
        row = index
        sequence = str(25 + index)
        code = codes[index]
        name = names[index]
        quantity = quantities[index]
        serial = "4013579"
        company_text = COMPANY

        if index == 5:
            sequence = "3O"          # 序号列 O/0 混淆
        if index == 9:
            code = "DZ152211O5126"   # 编码列 O/0 混淆
        if index == 13:
            quantity = "4O"          # 数字列 O/0 混淆
        if index == 17:
            company_text = "西安第三力复合材科技有限公口"  # 末字误识，同列一致性应纠正
        if index == 21:
            company_text = "西安第三力复合材科技有限公司"  # 已是多数派

        for col, text in enumerate([sequence, code, name, quantity, serial, company_text]):
            body.append({
                "row_start": row, "row_end": row,
                "col_start": col, "col_end": col,
                "words": text,
                "cell_location": [],
            })
    return {"log_id": "test", "table_num": 1, "tables_result": [{"body": body, "header": [], "footer": []}]}


class TableBuilderTests(unittest.TestCase):
    def test_grid_shape_and_reconstruction(self):
        grid = table_builder.build_grid(sample_api_result())
        self.assertEqual(len(grid), 22)
        self.assertEqual(len(grid[0]), 6)
        self.assertEqual(grid[0][1]["value"], "DZ14251330153")
        self.assertEqual(grid[-1][0]["value"], "46")

    def test_corrections(self):
        result = table_builder.postprocess(table_builder.build_grid(sample_api_result()))
        reasons = {item["reason"] for item in result["corrections"]}
        self.assertIn("数字列形近字纠正", reasons)
        self.assertIn("编码列规范化", reasons)
        self.assertIn("同列高频值一致性纠正", reasons)
        self.assertEqual(result["grid"][17][5]["value"], COMPANY)

    def test_rule_pass_rate_above_95(self):
        result = table_builder.postprocess(table_builder.build_grid(sample_api_result()))
        self.assertGreaterEqual(result["stats"]["rule_pass_rate"], 0.95)

    def test_merged_cells_and_header(self):
        api = {
            "tables_result": [{
                "header": [{"words": "代码"}],
                "footer": [{"words": "合计"}],
                "body": [
                    {"row_start": 0, "row_end": 0, "col_start": 0, "col_end": 1, "words": "A1"},
                    {"row_start": 0, "row_end": 0, "col_start": 2, "col_end": 2, "words": "B1"},
                ],
            }],
        }
        grid = table_builder.build_grid(api)
        self.assertEqual(grid[0][0]["value"], "代码")
        self.assertEqual(grid[-1][0]["value"], "合计")
        self.assertEqual(grid[1][0]["value"], "A1")

    def test_missing_first_row_is_filled(self):
        api = sample_api_result()
        body = api["tables_result"][0]["body"]
        # 删除首行序号与型号两个单元格，模拟顶部被裁切
        api["tables_result"][0]["body"] = [
            cell for cell in body
            if not (cell["row_start"] == 0 and cell["col_start"] in (0, 1))
        ]
        grid = table_builder.build_grid(api)
        result = table_builder.postprocess(grid)
        self.assertEqual(result["grid"][0][0]["value"], "25")
        self.assertEqual(result["grid"][0][1]["value"], "DZ14251330153")
        reasons = {item["reason"] for item in result["corrections"]}
        self.assertIn("首行序号规律补全", reasons)
        self.assertIn("首行型号规律补全", reasons)

    def test_excel_row_number_column_is_dropped(self):
        api = sample_api_result()
        body = api["tables_result"][0]["body"]
        for cell in body:
            cell["col_start"] += 1
            cell["col_end"] += 1
        for index in range(22):
            body.append({
                "row_start": index, "row_end": index,
                "col_start": 0, "col_end": 0,
                "words": str(266 + index),
            })
        grid = table_builder.build_grid(api)
        self.assertEqual(len(grid[0]), 6)
        self.assertEqual(grid[0][0]["value"], "25")

    def test_deskew_handles_hough_shapes(self):
        """HoughLinesP 在不同图像上返回 (N,1,4)/(N,4)/(4,) 时均不应崩溃。"""
        import numpy as np
        from unittest.mock import patch
        from backend import preprocessing

        img = np.full((400, 800, 3), 255, dtype=np.uint8)
        cases = [
            np.array([[[10, 10, 700, 12]]], dtype=np.int32),  # (1,1,4)
            np.array([[10, 10, 700, 12]], dtype=np.int32),      # (1,4)
            np.array([10, 10, 700, 12], dtype=np.int32),        # (4,)
        ]
        for lines in cases:
            with patch.object(preprocessing.cv2, "HoughLinesP", return_value=lines):
                out, angle = preprocessing._deskew(img)
                self.assertEqual(out.shape[:2], img.shape[:2])
                self.assertIsInstance(angle, float)

    def test_export_xlsx_and_csv(self):
        rows = [["序号", "名称"], ["1", "左车门下装饰外板"]]
        xlsx = table_builder.export_xlsx(rows)
        csv_bytes = table_builder.export_csv(rows)
        self.assertGreater(len(xlsx.getvalue()), 1000)
        self.assertIn("序号".encode("utf-8"), csv_bytes.getvalue())
        self.assertTrue(csv_bytes.getvalue().startswith(b"\xef\xbb\xbf"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
