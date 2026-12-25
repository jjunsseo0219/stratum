"""Pure-Python Office/HWP to Markdown converter with optional LibreOffice PDF cache."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import uuid
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as ET

from server import config

SUPPORTED_EXTENSIONS = (".hwpx", ".hwp", ".docx", ".pptx", ".xlsx", ".csv")
MAX_ZIP_ENTRY_BYTES = 20 * 1024 * 1024  # 20 MB per XML entry
MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024  # 50 MB total uncompressed per archive
MAX_ZLIB_DECOMPRESSED_BYTES = 20 * 1024 * 1024  # 20 MB per HWP stream
MAX_CSV_BYTES = 20 * 1024 * 1024  # 20 MB CSV cap


def _safe_zip_read(z: zipfile.ZipFile, name: str, total_budget: list[int]) -> bytes:
    """Read a zip member enforcing both per-entry and archive-wide uncompressed size limits."""
    info = z.getinfo(name)
    if info.file_size > MAX_ZIP_ENTRY_BYTES:
        raise ValueError(f"ZIP entry exceeds safety limit ({MAX_ZIP_ENTRY_BYTES} bytes): {name}")
    chunks: list[bytes] = []
    entry_read = 0
    with z.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            entry_read += len(chunk)
            total_budget[0] += len(chunk)
            if entry_read > MAX_ZIP_ENTRY_BYTES:
                raise ValueError(f"ZIP entry decompressed size exceeds limit: {name}")
            if total_budget[0] > MAX_ZIP_TOTAL_BYTES:
                raise ValueError("ZIP total decompressed size exceeds safety limit")
            chunks.append(chunk)
    return b"".join(chunks)


def _safe_zlib_decompress(raw: bytes, wbits: int) -> bytes:
    """Decompress zlib stream with an explicit output length cap."""
    decompressor = zlib.decompressobj(wbits)
    out = decompressor.decompress(raw, MAX_ZLIB_DECOMPRESSED_BYTES + 1)
    if len(out) > MAX_ZLIB_DECOMPRESSED_BYTES or decompressor.unconsumed_tail:
        raise ValueError("HWP stream decompressed size exceeds safety limit")
    out += decompressor.flush()
    if len(out) > MAX_ZLIB_DECOMPRESSED_BYTES:
        raise ValueError("HWP stream decompressed size exceeds safety limit")
    return out


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _sanitize_title(name: str, max_len: int = 64) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]+', " ", name or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned[:max_len].strip() or "office_doc")


def _escape_cell(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("|", "\\|")).strip()


def _md_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    if col_count == 0:
        return ""
    padded = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(_escape_cell(c) for c in padded[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(col_count)) + " |"
    body_lines = [
        "| " + " | ".join(_escape_cell(c) for c in r) + " |"
        for r in padded[1:]
    ]
    return "\n".join([header, sep, *body_lines])


def _clean_hwp_text(data: bytes) -> str:
    raw = data.decode("utf-16le", errors="ignore")
    out: list[str] = []
    for ch in raw:
        code = ord(ch)
        if code in (1, 2, 3, 4, 5, 6, 7, 8, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23):
            continue
        if code == 9:
            out.append("\t")
        elif code in (10, 13):
            out.append("\n")
        elif code < 32 or 0xD800 <= code <= 0xDFFF:
            continue
        else:
            out.append(ch)
    text = "".join(out)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _hwpx_collect_blocks(elem: ET.Element, out: list[str]) -> None:
    tag = _local_tag(elem.tag)
    if tag == "tbl":
        rows: list[list[str]] = []
        for tr in elem:
            if _local_tag(tr.tag) != "tr":
                continue
            row: list[str] = []
            for tc in tr:
                if _local_tag(tc.tag) != "tc":
                    continue
                cell_texts = [t.text for t in tc.iter() if _local_tag(t.tag) == "t" and t.text]
                row.append(" ".join("".join(cell_texts).split()))
            if row:
                rows.append(row)
        tbl_md = _md_table(rows)
        if tbl_md:
            out.append(tbl_md)
        return
    if tag == "p":
        # Check if this paragraph contains a nested table
        has_tbl = any(_local_tag(child.tag) == "tbl" for child in elem.iter() if child is not elem)
        if has_tbl:
            for child in elem:
                _hwpx_collect_blocks(child, out)
            return
        texts = [t.text for t in elem.iter() if _local_tag(t.tag) == "t" and t.text]
        line = "".join(texts).strip()
        if line:
            out.append(line)
        return
    for child in elem:
        _hwpx_collect_blocks(child, out)


def extract_hwpx(fp: Path) -> tuple[str, str]:
    blocks: list[str] = []
    budget = [0]
    with zipfile.ZipFile(str(fp), "r") as z:
        sections = [
            name for name in z.namelist()
            if name.startswith("Contents/section") and name.endswith(".xml")
        ]
        sections.sort(key=lambda n: int(m.group()) if (m := re.search(r"\d+", n)) else 0)
        for sec in sections:
            root = ET.fromstring(_safe_zip_read(z, sec, budget))
            _hwpx_collect_blocks(root, blocks)
    return "HWPX", "\n\n".join(blocks)


def extract_hwp(fp: Path) -> tuple[str, str]:
    if zipfile.is_zipfile(str(fp)):
        return extract_hwpx(fp)
    import olefile

    if not olefile.isOleFile(str(fp)):
        raise ValueError(f"유효한 HWP/HWPX 파일이 아닙니다: {fp.name}")
    paragraphs: list[str] = []
    ole = olefile.OleFileIO(str(fp))
    try:
        streams = [
            "/".join(s)
            for s in ole.listdir()
            if len(s) >= 2 and s[0] == "BodyText" and s[1].startswith("Section")
        ]
        streams.sort(key=lambda n: int(m.group()) if (m := re.search(r"\d+", n)) else 0)
        for sec_name in streams:
            raw = ole.openstream(sec_name).read()
            try:
                decompressed = _safe_zlib_decompress(raw, -15)
            except ValueError:
                raise
            except Exception:
                try:
                    decompressed = _safe_zlib_decompress(raw, zlib.MAX_WBITS)
                except ValueError:
                    raise
                except Exception:
                    decompressed = raw[:MAX_ZLIB_DECOMPRESSED_BYTES]
            pos = 0
            while pos + 4 <= len(decompressed):
                header = struct.unpack("<I", decompressed[pos : pos + 4])[0]
                pos += 4
                tag_id = header & 0x3FF
                size = (header >> 20) & 0xFFF
                if size == 0xFFF:
                    if pos + 4 > len(decompressed):
                        break
                    size = struct.unpack("<I", decompressed[pos : pos + 4])[0]
                    pos += 4
                if pos + size > len(decompressed):
                    break
                data = decompressed[pos : pos + size]
                pos += size
                if tag_id == 67:
                    cleaned = _clean_hwp_text(data)
                    if cleaned:
                        paragraphs.append(cleaned)
    finally:
        ole.close()
    return "HWP", "\n\n".join(paragraphs)


def extract_docx(fp: Path) -> tuple[str, str]:
    blocks: list[str] = []
    budget = [0]
    with zipfile.ZipFile(str(fp), "r") as z:
        root = ET.fromstring(_safe_zip_read(z, "word/document.xml", budget))
    body = next((el for el in root if _local_tag(el.tag) == "body"), root)
    for child in body:
        tag = _local_tag(child.tag)
        if tag == "p":
            heading_level = 0
            for el in child.iter():
                if _local_tag(el.tag) == "pStyle":
                    for k, v in el.attrib.items():
                        if _local_tag(k) == "val":
                            hm = re.match(r"^(?:Heading|heading|제목)\s*([1-6])$", str(v).strip())
                            if hm:
                                heading_level = int(hm.group(1))
            texts = [el.text for el in child.iter() if _local_tag(el.tag) == "t" and el.text]
            line = "".join(texts).strip()
            if line:
                blocks.append(f"{'#' * heading_level} {line}" if heading_level else line)
        elif tag == "tbl":
            rows: list[list[str]] = []
            for tr in child:
                if _local_tag(tr.tag) != "tr":
                    continue
                row: list[str] = []
                for tc in tr:
                    if _local_tag(tc.tag) != "tc":
                        continue
                    p_texts: list[str] = []
                    for p in tc:
                        if _local_tag(p.tag) == "p":
                            ts = [t.text for t in p.iter() if _local_tag(t.tag) == "t" and t.text]
                            if ts:
                                p_texts.append("".join(ts).strip())
                    row.append(" ".join(p_texts))
                if row:
                    rows.append(row)
            tbl_md = _md_table(rows)
            if tbl_md:
                blocks.append(tbl_md)
    return "DOCX", "\n\n".join(blocks)


def extract_pptx(fp: Path) -> tuple[str, str]:
    blocks: list[str] = []
    budget = [0]
    with zipfile.ZipFile(str(fp), "r") as z:
        slides = [
            name for name in z.namelist()
            if re.match(r"^ppt/slides/slide\d+\.xml$", name)
        ]
        slides.sort(key=lambda n: int(m.group(1)) if (m := re.search(r"(\d+)\.xml$", n)) else 0)
        for idx, sname in enumerate(slides, start=1):
            root = ET.fromstring(_safe_zip_read(z, sname, budget))
            slide_parts: list[str] = [f"## 슬라이드 {idx}"]
            for el in root.iter():
                tag = _local_tag(el.tag)
                if tag == "tbl":
                    rows: list[list[str]] = []
                    for tr in el:
                        if _local_tag(tr.tag) != "tr":
                            continue
                        row: list[str] = []
                        for tc in tr:
                            if _local_tag(tc.tag) != "tc":
                                continue
                            ts = [t.text for t in tc.iter() if _local_tag(t.tag) == "t" and t.text]
                            row.append(" ".join("".join(ts).split()))
                        if row:
                            rows.append(row)
                    tbl_md = _md_table(rows)
                    if tbl_md:
                        slide_parts.append(tbl_md)
                elif tag == "txBody":
                    for p in el:
                        if _local_tag(p.tag) != "p":
                            continue
                        ts = [t.text for t in p.iter() if _local_tag(t.tag) == "t" and t.text]
                        line = "".join(ts).strip()
                        if line:
                            slide_parts.append(line)
            blocks.append("\n\n".join(slide_parts))
    return "PPTX", "\n\n".join(blocks)


def _col_ref_to_idx(cell_ref: str) -> int:
    m = re.match(r"^([A-Za-z]+)", cell_ref or "")
    if not m:
        return 0
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def extract_xlsx(fp: Path, max_rows: int = 200) -> tuple[str, str]:
    blocks: list[str] = []
    budget = [0]
    with zipfile.ZipFile(str(fp), "r") as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sst = ET.fromstring(_safe_zip_read(z, "xl/sharedStrings.xml", budget))
            for si in sst:
                if _local_tag(si.tag) != "si":
                    continue
                ts = [t.text for t in si.iter() if _local_tag(t.tag) == "t" and t.text]
                shared.append("".join(ts))

        rels_map: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rels_root = ET.fromstring(_safe_zip_read(z, "xl/_rels/workbook.xml.rels", budget))
            for rel in rels_root:
                if _local_tag(rel.tag) != "Relationship":
                    continue
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "").lstrip("/")
                if target and not target.startswith("xl/"):
                    target = f"xl/{target}"
                if rid and target:
                    rels_map[rid] = target

        sheets: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(_safe_zip_read(z, "xl/workbook.xml", budget))
            for el in wb.iter():
                if _local_tag(el.tag) != "sheet":
                    continue
                sname = el.attrib.get("name", "Sheet")
                rid = ""
                for k, v in el.attrib.items():
                    if _local_tag(k) == "id":
                        rid = v
                        break
                target = rels_map.get(rid, "")
                if target in names:
                    sheets.append((sname, target))

        if not sheets:
            ws_list = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
            sheets = [(Path(n).stem, n) for n in ws_list]

        for sheet_name, sheet_path in sheets:
            ws = ET.fromstring(_safe_zip_read(z, sheet_path, budget))
            rows: list[list[str]] = []
            truncated = False
            for el in ws.iter():
                if _local_tag(el.tag) != "row":
                    continue
                if len(rows) >= max_rows:
                    truncated = True
                    break
                row_map: dict[int, str] = {}
                max_col = -1
                seq_col = 0
                for c in el:
                    if _local_tag(c.tag) != "c":
                        continue
                    cref = c.attrib.get("r", "")
                    col_idx = _col_ref_to_idx(cref) if cref else seq_col
                    seq_col = col_idx + 1
                    ctype = c.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        ts = [t.text for t in c.iter() if _local_tag(t.tag) == "t" and t.text]
                        val = "".join(ts)
                    else:
                        v_el = next((ch for ch in c if _local_tag(ch.tag) == "v"), None)
                        raw_v = (v_el.text or "").strip() if v_el is not None else ""
                        if ctype == "s" and raw_v.isdigit():
                            si = int(raw_v)
                            val = shared[si] if 0 <= si < len(shared) else raw_v
                        elif ctype == "b":
                            val = "TRUE" if raw_v == "1" else "FALSE"
                        else:
                            val = raw_v
                    row_map[col_idx] = val
                    if col_idx > max_col:
                        max_col = col_idx
                if max_col >= 0:
                    row_vals = [row_map.get(ci, "") for ci in range(max_col + 1)]
                    if any(cell.strip() for cell in row_vals):
                        rows.append(row_vals)
            section = f"## 시트: {sheet_name}"
            tbl = _md_table(rows)
            if tbl:
                section += f"\n\n{tbl}"
            if truncated:
                section += f"\n\n> (최대 {max_rows}행까지만 표시했습니다.)"
            blocks.append(section)
    return "XLSX", "\n\n".join(blocks)


def extract_csv(fp: Path, max_rows: int = 200) -> tuple[str, str]:
    if fp.stat().st_size > MAX_CSV_BYTES:
        raise ValueError(f"CSV file exceeds safety limit ({MAX_CSV_BYTES} bytes)")
    text = ""
    raw_bytes = fp.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp949"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        text = raw_bytes.decode("utf-8", errors="replace")

    reader = csv.reader(io.StringIO(text))
    rows: list[list[str]] = []
    truncated = False
    for r in reader:
        if len(rows) >= max_rows:
            truncated = True
            break
        rows.append(r)
    md = _md_table(rows)
    if truncated:
        md += f"\n\n> (최대 {max_rows}행까지만 표시했습니다.)"
    return "CSV", md


def extract_office_content(src_path: Path) -> tuple[str, str]:
    ext = src_path.suffix.lower()
    try:
        if ext == ".hwpx":
            return extract_hwpx(src_path)
        if ext == ".hwp":
            return extract_hwp(src_path)
        if ext == ".docx":
            return extract_docx(src_path)
        if ext == ".pptx":
            return extract_pptx(src_path)
        if ext == ".xlsx":
            return extract_xlsx(src_path)
        if ext == ".csv":
            return extract_csv(src_path)
    except ValueError:
        raise
    except zipfile.BadZipFile as exc:
        raise ValueError(
            "손상되었거나 암호가 걸린 문서 파일입니다. 원본 앱에서 암호를 해제하거나 다시 저장한 뒤 시도해 주세요."
        ) from exc
    except ET.ParseError as exc:
        raise ValueError(
            "문서 내부 XML 구조가 손상되어 읽을 수 없습니다. 원본 앱에서 다른 이름으로 저장한 뒤 다시 시도해 주세요."
        ) from exc
    except ImportError as exc:
        raise ValueError(
            "구형 HWP(.hwp) 변환 모듈(olefile)이 설치되어 있지 않습니다. HWPX 형식으로 저장하거나 olefile을 설치해 주세요."
        ) from exc
    except OSError as exc:
        raise ValueError("문서 파일을 읽을 수 없습니다. 파일이 다른 앱에서 잠겨 있지 않은지 확인해 주세요.") from exc
    raise ValueError(f"지원하지 않는 파일 형식입니다: {ext}")


def find_soffice() -> str | None:
    env_exe = os.environ.get("STRATUM_SOFFICE_EXE", "").strip()
    if env_exe and Path(env_exe).is_file():
        return env_exe
    found = shutil.which("soffice")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def try_render_pdf_cache(src_path: Path, dest_pdf: Path) -> bool:
    soffice = find_soffice()
    if not soffice:
        return False
    try:
        with tempfile.TemporaryDirectory() as out_dir:
            profile_dir = Path(out_dir) / "lo_profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("STRATUM_TOKEN", "STRATUM_AGENT_TOKEN")
            }
            proc = subprocess.run(
                [
                    soffice,
                    f"-env:UserInstallation={profile_dir.as_uri()}",
                    "--headless",
                    "--norestore",
                    "--nologo",
                    "--nodefault",
                    "--nofirststartwizard",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    out_dir,
                    str(src_path),
                ],
                capture_output=True,
                timeout=45,
                env=env,
            )
            if proc.returncode != 0:
                return False
            produced = Path(out_dir) / f"{src_path.stem}.pdf"
            if not produced.is_file():
                pdfs = list(Path(out_dir).glob("*.pdf"))
                if not pdfs:
                    return False
                produced = pdfs[0]
            dest_pdf.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(produced), str(dest_pdf))
            return True
    except Exception:
        return False


class OfficeConverterWorker:
    """Converts HWP/HWPX/DOCX/PPTX/XLSX/CSV files into Karpathy LLM Wiki Markdown notes."""

    def health(self) -> dict[str, Any]:
        soffice = find_soffice()
        return {
            "supported_extensions": list(SUPPORTED_EXTENSIONS),
            "libreoffice_available": bool(soffice),
            "libreoffice_path": soffice,
        }

    def convert_to_vault(
        self,
        src_path: Path,
        sha256: str,
        vault_service: Any,
        category: str = "",
        render_pdf: bool = True,
    ) -> dict[str, Any]:
        raw_cat = (category or "").strip().strip("/\\")
        if (
            raw_cat
            and "/" not in raw_cat
            and "\\" not in raw_cat
            and raw_cat not in (".", "..")
            and not raw_cat.startswith(".")
            and raw_cat not in config.SKIP_DIRS
            and not config.is_sensitive_path(raw_cat)
        ):
            target_cat = raw_cat
        else:
            cats = config.get_vault_categories()
            target_cat = cats[0] if cats else "converted"
        clean_stem = _sanitize_title(src_path.stem)
        source_format, body_md = extract_office_content(src_path)

        pdf_cache_rel = ""
        libreoffice_used = False
        if render_pdf and src_path.suffix.lower() in (".hwpx", ".hwp", ".docx", ".pptx", ".xlsx"):
            dest_pdf = config.VAULT_ROOT / target_cat / f"{clean_stem}.pdf"
            if dest_pdf.exists():
                dest_pdf = config.VAULT_ROOT / target_cat / f"{clean_stem}_{sha256[:6]}.pdf"
            while dest_pdf.exists():
                dest_pdf = config.VAULT_ROOT / target_cat / f"{clean_stem}_{sha256[:6]}_{uuid.uuid4().hex[:4]}.pdf"
            if try_render_pdf_cache(src_path, dest_pdf):
                pdf_cache_rel = config.to_rel_posix(dest_pdf)
                libreoffice_used = True

        note_rel = f"{target_cat}/{clean_stem}.md"
        if (config.VAULT_ROOT / note_rel).exists():
            note_rel = f"{target_cat}/{clean_stem}_{sha256[:6]}.md"
        while (config.VAULT_ROOT / note_rel).exists():
            note_rel = f"{target_cat}/{clean_stem}_{sha256[:6]}_{uuid.uuid4().hex[:4]}.md"

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        pdf_line = f"\n> 레이아웃 확인용 PDF 캐시: ![[{Path(pdf_cache_rel).name}]]" if pdf_cache_rel else ""
        md_content = (
            f"---\n"
            f"title: {json.dumps(clean_stem, ensure_ascii=False)}\n"
            f"category: {target_cat}\n"
            f"tags: [\"{target_cat}\", \"문서변환\", \"{source_format.lower()}\"]\n"
            f"updated: {now_str}\n"
            f"source_file: {json.dumps(src_path.name, ensure_ascii=False)}\n"
            f"source_format: \"{source_format}\"\n"
            f"source_sha256: \"{sha256}\"\n"
            f"pdf_cache: {json.dumps(pdf_cache_rel, ensure_ascii=False)}\n"
            f"---\n\n"
            f"# {clean_stem}\n\n"
            f"> [!ABSTRACT]\n"
            f"> **`{source_format}`** 원본 문서(`{src_path.name}`)를 검색·그래프·AI 활용을 위해 마크다운으로 변환한 노트입니다.\n"
            f"> 총 **{len(body_md):,}자**가 추출되었으며, 필요 시 `문서 변환` 탭의 `[원본 기본 앱으로 열기]`로 원본을 바로 열 수 있습니다.{pdf_line}\n\n"
            f"{body_md.strip() or '*(추출된 본문 텍스트가 없습니다.)*'}\n\n"
            f"## 📝 변경 이력\n"
            f"- **{datetime.now().strftime('%Y-%m-%d %H:%M')}**: `office-converter` 플러그인으로 `{source_format}` → `.md` 자동 변환.\n"
        )

        vault_service.save_note(note_rel, md_content, record_recovery=True, force_snapshot=True)
        return {
            "output_note_path": note_rel,
            "pdf_cache_path": pdf_cache_rel,
            "source_format": source_format,
            "char_count": len(body_md),
            "category": target_cat,
            "libreoffice_used": libreoffice_used,
        }
