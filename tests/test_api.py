"""接口冒烟测试：用模拟百度响应走通完整 HTTP 链路（不消耗真实 OCR 额度）。"""
from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import app as app_module  # noqa: E402
from backend import ocr_client, table_builder  # noqa: E402
from test_pipeline import sample_api_result  # noqa: E402


def make_test_image() -> bytes:
    image = np.full((600, 900, 3), 255, dtype=np.uint8)
    for y in range(100, 501, 50):
        cv2.line(image, (80, y), (820, y), (0, 0, 0), 2)
    for x in range(80, 821, 120):
        cv2.line(image, (x, 100), (x, 500), (0, 0, 0), 2)
    success, buffer = cv2.imencode(".jpg", image)
    assert success
    return buffer.tobytes()


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app_module.app)

    def test_homepage_and_health(self):
        self.assertEqual(self.client.get("/api/health").json()["ok"], True)
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("图转表格", home.text)

    def test_empty_table_triggers_retry(self):
        """百度首次返回空 tables_result 时，自动换模式重试并成功。"""
        calls = []

        def fake_recognize(image_bytes: bytes) -> dict:
            calls.append(len(image_bytes))
            if len(calls) == 1:
                return {"tables_result": []}
            return sample_api_result()

        with patch.object(app_module.ocr_client, "recognize_table", side_effect=fake_recognize):
            response = self.client.post(
                "/api/recognize",
                files={"file": ("t.jpg", make_test_image(), "image/jpeg")},
                data={"mode": "auto"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertGreater(len(body["rows"]), 0)
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(body.get("mode_used"), "auto")

    def test_full_recognize_pipeline_with_mocked_ocr(self):
        with patch.object(ocr_client, "recognize_table", return_value=sample_api_result()):
            response = self.client.post(
                "/api/recognize",
                files={"file": ("table.jpg", make_test_image(), "image/jpeg")},
                data={"mode": "auto"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(len(data["rows"]), 22)
        self.assertEqual(len(data["rows"][0]), 6)
        self.assertGreaterEqual(data["stats"]["rule_pass_rate"], 0.95)
        self.assertTrue(data["preview_url"].startswith("/api/preview/"))
        preview = self.client.get(data["preview_url"])
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.headers["content-type"], "image/jpeg")

    def test_export_xlsx_and_csv(self):
        payload = {"rows": [["序号", "名称"], ["25", "左车门下装饰外板"]]}
        xlsx = self.client.post("/api/export", json={**payload, "format": "xlsx"})
        self.assertEqual(xlsx.status_code, 200)
        self.assertTrue(xlsx.content.startswith(b"PK"))
        csv = self.client.post("/api/export", json={**payload, "format": "csv"})
        self.assertEqual(csv.status_code, 200)
        self.assertTrue(csv.content.startswith(b"\xef\xbb\xbf"))

    def test_compare_with_truth_xlsx(self):
        truth = table_builder.to_rows(table_builder.build_grid(sample_api_result()))
        actual = [row[:] for row in truth]
        actual[0][2] = "错误名称"

        workbook = Workbook()
        sheet = workbook.active
        for row in truth:
            sheet.append(row)
        stream = io.BytesIO()
        workbook.save(stream)

        response = self.client.post(
            "/api/compare",
            files={"file": ("truth.xlsx", stream.getvalue(),
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"rows": json.dumps(actual)},
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["comparable"], 132)
        self.assertEqual(data["exact"], 131)
        self.assertTrue(data["target_met"])
        self.assertEqual(len(data["mismatches"]), 1)

    def test_batch_recognize_and_export(self):
        with patch.object(ocr_client, "recognize_table", return_value=sample_api_result()):
            response = self.client.post(
                "/api/recognize-batch",
                files=[
                    ("files", ("a.jpg", make_test_image(), "image/jpeg")),
                    ("files", ("b.jpg", make_test_image(), "image/jpeg")),
                ],
                data={"mode": "auto"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["succeeded"], 2)
        self.assertEqual(len(data["results"][0]["rows"]), 22)

        exported = self.client.post("/api/export-batch", json={
            "tables": [
                {"name": "a.jpg", "rows": data["results"][0]["rows"]},
                {"name": "b.jpg", "rows": data["results"][1]["rows"]},
            ],
            "format": "xlsx",
        })
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertTrue(exported.content.startswith(b"PK"))

    def test_missing_credentials_returns_clear_error(self):
        local_file = ROOT / "config" / "local.json"
        backup = local_file.read_bytes() if local_file.exists() else None
        if local_file.exists():
            local_file.unlink()
        try:
            response = self.client.post(
                "/api/recognize",
                files={"file": ("table.jpg", make_test_image(), "image/jpeg")},
                data={"mode": "auto"},
            )
            self.assertEqual(response.status_code, 401)
            self.assertIn("密钥", response.json()["error"])
        finally:
            if backup is not None:
                local_file.write_bytes(backup)


if __name__ == "__main__":
    unittest.main(verbosity=2)
