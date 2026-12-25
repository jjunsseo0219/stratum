"""Isolated tests for Phase 2-B office-converter plugin (HWPX, DOCX, PPTX, XLSX, CSV)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _make_sample_hwpx(dest: Path) -> None:
    sec_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
        'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
        "<hp:p><hp:run><hp:t>한글 HWPX 문단 테스트</hp:t></hp:run></hp:p>"
        "<hp:p><hp:tbl>"
        "<hp:tr><hp:tc><hp:p><hp:run><hp:t>과목</hp:t></hp:run></hp:p></hp:tc>"
        "<hp:tc><hp:p><hp:run><hp:t>점수</hp:t></hp:run></hp:p></hp:tc></hp:tr>"
        "<hp:tr><hp:tc><hp:p><hp:run><hp:t>수학</hp:t></hp:run></hp:p></hp:tc>"
        "<hp:tc><hp:p><hp:run><hp:t>98</hp:t></hp:run></hp:p></hp:tc></hp:tr>"
        "</hp:tbl></hp:p>"
        "</hs:sec>"
    )
    with zipfile.ZipFile(str(dest), "w") as z:
        z.writestr("Contents/section0.xml", sec_xml)


def _make_sample_docx(dest: Path) -> None:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>수행평가 보고서 제목</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>본문 설명 문단입니다.</w:t></w:r></w:p>"
        "<w:tbl>"
        "<w:tr><w:tc><w:p><w:r><w:t>항목</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>결과</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>실험A</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>성공</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(str(dest), "w") as z:
        z.writestr("word/document.xml", doc_xml)


def _make_sample_pptx(dest: Path) -> None:
    s1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>첫 번째 슬라이드 제목</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    s2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>두 번째 슬라이드 결론</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    with zipfile.ZipFile(str(dest), "w") as z:
        z.writestr("ppt/slides/slide1.xml", s1)
        z.writestr("ppt/slides/slide2.xml", s2)


def _make_sample_xlsx(dest: Path) -> None:
    sst = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>이름</t></si><si><t>점수</t></si><si><t>홍길동</t></si><si><t>비고</t></si>"
        "</sst>"
    )
    wb = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="성적표" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>'
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="D1" t="s"><v>3</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>99</v></c><c r="D2" t="inlineStr"><is><t>우수</t></is></c></row>'
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(str(dest), "w") as z:
        z.writestr("xl/sharedStrings.xml", sst)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/worksheets/sheet1.xml", sheet1)


class TestOfficePhase2B(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.inbox = Path(self.tmp_inbox.name)

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_RECOVERY_DIR",
                "STRATUM_INBOX_DIR",
                "STRATUM_INBOX_INDEX_FILE",
                "STRATUM_PLUGIN_STATE_FILE",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_RECOVERY_DIR"] = str(self.app_data / "recovery")
        os.environ["STRATUM_INBOX_DIR"] = str(self.inbox)
        os.environ["STRATUM_INBOX_INDEX_FILE"] = str(self.app_data / "inbox-index.json")
        os.environ["STRATUM_PLUGIN_STATE_FILE"] = str(self.app_data / "plugin-state.json")
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""

        from server import config, main as srv_main
        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()
        config.INBOX_DIR = self.inbox.resolve()
        config.INBOX_INDEX_FILE = (self.app_data / "inbox-index.json").resolve()
        config.PLUGIN_STATE_FILE = (self.app_data / "plugin-state.json").resolve()
        config.PLUGINS_DIR = (ROOT_DIR / "plugins").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""

        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        self.client = TestClient(srv_main.app)

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_inbox.cleanup()

    def test_office_plugin_manifest_valid(self) -> None:
        res = self.client.get("/api/plugins")
        self.assertEqual(res.status_code, 200)
        plugins = {p["id"]: p for p in res.json()["plugins"]}
        self.assertIn("office-converter", plugins)
        self.assertTrue(plugins["office-converter"]["valid"])
        self.assertTrue(plugins["office-converter"]["enabled"])

        health = self.client.get("/api/office/health")
        self.assertEqual(health.status_code, 200)
        self.assertIn(".hwpx", health.json()["supported_extensions"])

    def test_office_scan_and_convert_all_formats(self) -> None:
        office_dir = self.inbox / "office"
        office_dir.mkdir(parents=True)
        hwpx_fp = office_dir / "sample_kr.hwpx"
        _make_sample_hwpx(hwpx_fp)

        s1 = self.client.post("/api/office/scan").json()
        self.assertEqual(len(s1["added"]), 1)
        hwpx_id = s1["added"][0]["id"]
        s2 = self.client.post("/api/office/scan").json()
        self.assertEqual(len(s2["added"]), 0)
        self.assertEqual(len(s2["duplicates"]), 1)

        r_hwpx = self.client.post(
            "/api/office/convert",
            json={"item_id": hwpx_id, "category": "수행평가", "render_pdf": False},
        )
        self.assertEqual(r_hwpx.status_code, 200)
        hwpx_md = (self.vault / r_hwpx.json()["item"]["output_note_path"]).read_text(encoding="utf-8")
        self.assertIn("한글 HWPX 문단 테스트", hwpx_md)
        self.assertIn("| 과목 | 점수 |", hwpx_md)
        # Ensure table text was not duplicated as a separate paragraph
        self.assertEqual(hwpx_md.count("수학"), 1)

        src = office_dir
        docx_fp = src / "report.docx"
        pptx_fp = src / "deck.pptx"
        xlsx_fp = src / "scores.xlsx"
        csv_fp = src / "list.csv"
        _make_sample_docx(docx_fp)
        _make_sample_pptx(pptx_fp)
        _make_sample_xlsx(xlsx_fp)
        csv_fp.write_text("항목,값\n예산,10000\n", encoding="utf-8-sig")

        r_docx = self.client.post("/api/office/convert", json={"file_path": str(docx_fp), "category": "수행평가", "render_pdf": False})
        self.assertEqual(r_docx.status_code, 200)
        docx_md = (self.vault / r_docx.json()["item"]["output_note_path"]).read_text(encoding="utf-8")
        self.assertIn("# 수행평가 보고서 제목", docx_md)
        self.assertIn("| 실험A | 성공 |", docx_md)

        r_pptx = self.client.post("/api/office/convert", json={"file_path": str(pptx_fp), "category": "학생자치", "render_pdf": False})
        self.assertEqual(r_pptx.status_code, 200)
        pptx_md = (self.vault / r_pptx.json()["item"]["output_note_path"]).read_text(encoding="utf-8")
        self.assertIn("## 슬라이드 1", pptx_md)
        self.assertIn("두 번째 슬라이드 결론", pptx_md)

        r_xlsx = self.client.post("/api/office/convert", json={"file_path": str(xlsx_fp), "category": "내신", "render_pdf": False})
        self.assertEqual(r_xlsx.status_code, 200)
        xlsx_md = (self.vault / r_xlsx.json()["item"]["output_note_path"]).read_text(encoding="utf-8")
        self.assertIn("## 시트: 성적표", xlsx_md)
        self.assertIn("| 홍길동 | 99 |  | 우수 |", xlsx_md)

        r_csv = self.client.post("/api/office/convert", json={"file_path": str(csv_fp), "category": "프로젝트", "render_pdf": False})
        self.assertEqual(r_csv.status_code, 200)
        csv_md = (self.vault / r_csv.json()["item"]["output_note_path"]).read_text(encoding="utf-8")
        self.assertIn("| 예산 | 10000 |", csv_md)

        # Duplicate resubmit returns duplicate=True without creating a second note
        dup = self.client.post("/api/office/convert", json={"file_path": str(csv_fp), "category": "프로젝트", "render_pdf": False})
        self.assertEqual(dup.status_code, 200)
        self.assertTrue(dup.json()["duplicate"])

    def test_office_dynamic_category_and_friendly_error(self) -> None:
        office_dir = self.inbox / "office"
        office_dir.mkdir(parents=True, exist_ok=True)
        docx_fp = office_dir / "custom_cat.docx"
        _make_sample_docx(docx_fp)

        # User-specified custom category must be honored (no silent '수행평가' override)
        r_ok = self.client.post(
            "/api/office/convert",
            json={"file_path": str(docx_fp), "category": "notes", "render_pdf": False},
        )
        self.assertEqual(r_ok.status_code, 200)
        out_path = r_ok.json()["item"]["output_note_path"]
        self.assertTrue(out_path.startswith("notes/"), f"Expected notes/, got {out_path}")

        # Corrupted DOCX returns HTTP 400 with user-friendly message (never 500)
        bad_fp = office_dir / "corrupt.docx"
        bad_fp.write_bytes(b"NOT_A_VALID_ZIP_DOCX")
        r_bad = self.client.post(
            "/api/office/convert",
            json={"file_path": str(bad_fp), "category": "notes", "render_pdf": False},
        )
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("손상", r_bad.json()["error"])


if __name__ == "__main__":
    unittest.main()
