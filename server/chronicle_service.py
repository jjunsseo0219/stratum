"""Decision & Interest Chronicle (Chronicle) aggregation and retrospective generator for Stratum."""

from __future__ import annotations

import calendar
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import config
from .graph_bridge import GraphBridge
from .vault_service import VaultService, normalize_tags, parse_frontmatter

_CHANGELOG_HEADER_RE = re.compile(r"^##\s*(?:📝\s*)?변경\s*이력\b", re.IGNORECASE)
_CHANGELOG_BOLD_RE = re.compile(
    r"^\s*[-*]\s*\*\*(\d{4}-\d{2}-\d{2})(?:[^*]*)\*\*\s*[:：\-—]?\s*(.+)$"
)
_CHANGELOG_PLAIN_RE = re.compile(
    r"^\s*[-*]\s*(\d{4}-\d{2}-\d{2})(?:\s+\d{2}:\d{2})?\s*[:：\-—]\s*(.+)$"
)
_LOG_HEADER_RE = re.compile(
    r"^##\s*\[(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?\]\s*([^|\r\n]+?)\s*\|\s*(.+)$"
)
_LOG_DETAIL_RE = re.compile(r"^\s*[-*]\s*\*\*상세\*\*\s*[:：]\s*(.+)$")
_PAST_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_")
_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$", re.IGNORECASE)
_YEAR_RE = re.compile(r"^(\d{4})$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def resolve_period(
    period: str = "all",
    start_date: str = "",
    end_date: str = "",
    today: date | None = None,
) -> tuple[str, str, str]:
    """Resolve period shortcut or explicit bounds into (start_iso, end_iso, label)."""
    ref = today or date.today()
    s_in = (start_date or "").strip()
    e_in = (end_date or "").strip()
    if (s_in and _ISO_DATE_RE.match(s_in)) or (e_in and _ISO_DATE_RE.match(e_in)):
        start_out = s_in if _ISO_DATE_RE.match(s_in) else "1970-01-01"
        end_out = e_in if _ISO_DATE_RE.match(e_in) else ref.isoformat()
        if start_out > end_out:
            start_out, end_out = end_out, start_out
        return start_out, end_out, f"{start_out}~{end_out}"

    raw_p = (period or "all").strip()
    low = raw_p.lower()

    if low == "all" or not low:
        return "", "", "전체 기간"
    if low == "30d":
        st = ref - timedelta(days=29)
        return st.isoformat(), ref.isoformat(), "최근 30일"
    if low == "90d":
        st = ref - timedelta(days=89)
        return st.isoformat(), ref.isoformat(), "최근 90일"
    if low == "quarter":
        q = ((ref.month - 1) // 3) + 1
        sm = (q - 1) * 3 + 1
        em = sm + 2
        last_day = calendar.monthrange(ref.year, em)[1]
        return date(ref.year, sm, 1).isoformat(), date(ref.year, em, last_day).isoformat(), f"{ref.year}-Q{q}"
    if low == "year":
        return f"{ref.year}-01-01", f"{ref.year}-12-31", f"{ref.year}"

    qm = _QUARTER_RE.match(raw_p)
    if qm:
        yr = int(qm.group(1))
        q = int(qm.group(2))
        sm = (q - 1) * 3 + 1
        em = sm + 2
        last_day = calendar.monthrange(yr, em)[1]
        return date(yr, sm, 1).isoformat(), date(yr, em, last_day).isoformat(), f"{yr}-Q{q}"

    ym = _YEAR_RE.match(raw_p)
    if ym:
        yr = int(ym.group(1))
        return f"{yr}-01-01", f"{yr}-12-31", f"{yr}"

    return "", "", "전체 기간"


def _strip_past_prefix(stem: str) -> str:
    cleaned = _PAST_DATE_RE.sub("", stem)
    cleaned = re.sub(r"^(?:lint|\d+)_", "", cleaned)
    return cleaned.strip() or stem


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]+', "_", text).strip().strip("_")
    return cleaned[:60] or "전체"


def _in_range(d_str: str, start_iso: str, end_iso: str) -> bool:
    if not d_str or len(d_str) < 10:
        return False
    day = d_str[:10]
    if start_iso and day < start_iso:
        return False
    if end_iso and day > end_iso:
        return False
    return True


def _extract_changelog_entries(raw: str) -> list[tuple[str, str]]:
    lines = raw.splitlines()
    entries: list[tuple[str, str]] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if not in_section:
            if _CHANGELOG_HEADER_RE.match(stripped):
                in_section = True
            continue
        if stripped.startswith("## ") or stripped == "---":
            break
        m = _CHANGELOG_BOLD_RE.match(line) or _CHANGELOG_PLAIN_RE.match(line)
        if m:
            d_str = m.group(1).strip()
            detail = m.group(2).strip()
            if detail:
                entries.append((d_str, detail))
    return entries


def _compute_interest_shifts(monthly_buckets: list[dict[str, Any]]) -> dict[str, Any]:
    if len(monthly_buckets) < 2:
        return {
            "compared": False,
            "early_label": "",
            "late_label": "",
            "rising_categories": [],
            "cooling_categories": [],
            "rising_tags": [],
            "fading_tags": [],
        }

    mid = len(monthly_buckets) // 2
    early_slice = monthly_buckets[:mid]
    late_slice = monthly_buckets[mid:]
    early_label = (
        early_slice[0]["month"]
        if len(early_slice) == 1
        else f"{early_slice[0]['month']}~{early_slice[-1]['month']}"
    )
    late_label = (
        late_slice[0]["month"]
        if len(late_slice) == 1
        else f"{late_slice[0]['month']}~{late_slice[-1]['month']}"
    )

    early_cats: Counter[str] = Counter()
    late_cats: Counter[str] = Counter()
    early_tags: Counter[str] = Counter()
    late_tags: Counter[str] = Counter()

    for b in early_slice:
        for cat, cnt in b["by_category"].items():
            early_cats[cat] += cnt
        for tg in b.get("_tag_counts", {}).items():
            early_tags[tg[0]] += tg[1]

    for b in late_slice:
        for cat, cnt in b["by_category"].items():
            late_cats[cat] += cnt
        for tg in b.get("_tag_counts", {}).items():
            late_tags[tg[0]] += tg[1]

    early_total = max(1, sum(early_cats.values()))
    late_total = max(1, sum(late_cats.values()))
    all_cats = sorted(set(early_cats) | set(late_cats))

    cat_deltas: list[dict[str, Any]] = []
    for cat in all_cats:
        e_pct = round((early_cats[cat] / early_total) * 100.0, 1)
        l_pct = round((late_cats[cat] / late_total) * 100.0, 1)
        delta = round(l_pct - e_pct, 1)
        cat_deltas.append({
            "category": cat,
            "early_pct": e_pct,
            "late_pct": l_pct,
            "delta_pct": delta,
        })

    rising_categories = sorted(
        [c for c in cat_deltas if c["delta_pct"] > 0],
        key=lambda x: -x["delta_pct"],
    )[:4]
    cooling_categories = sorted(
        [c for c in cat_deltas if c["delta_pct"] < 0],
        key=lambda x: x["delta_pct"],
    )[:4]

    all_tags = sorted(set(early_tags) | set(late_tags))
    tag_deltas: list[dict[str, Any]] = []
    for tag in all_tags:
        ec = early_tags[tag]
        lc = late_tags[tag]
        d = lc - ec
        if d != 0:
            tag_deltas.append({
                "tag": tag,
                "early_count": ec,
                "late_count": lc,
                "delta": d,
            })

    rising_tags = sorted([t for t in tag_deltas if t["delta"] > 0], key=lambda x: (-x["delta"], -x["late_count"]))[:6]
    fading_tags = sorted([t for t in tag_deltas if t["delta"] < 0], key=lambda x: (x["delta"], x["late_count"]))[:6]

    return {
        "compared": True,
        "early_label": early_label,
        "late_label": late_label,
        "rising_categories": rising_categories,
        "cooling_categories": cooling_categories,
        "rising_tags": rising_tags,
        "fading_tags": fading_tags,
    }


def _render_retrospective_markdown(data: dict[str, Any]) -> str:
    summary = data["summary"]
    label = str(summary["period_label"])
    date_range = (
        f"{summary['start_date']} ~ {summary['end_date']}"
        if summary["start_date"] or summary["end_date"]
        else "전체 기록"
    )
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    cat_totals: dict[str, int] = summary.get("category_totals") or {}
    top_cat = max(cat_totals.items(), key=lambda x: x[1])[0] if cat_totals else "없음"
    shifts = data.get("interest_shifts") or {}
    rising_txt = (
        ", ".join(f"{c['category']} (+{c['delta_pct']}%p)" for c in shifts.get("rising_categories", [])[:3])
        or "변화 데이터 부족"
    )

    lines: list[str] = [
        "---",
        f'title: "[연대기] {label} 의사결정·관심사 회고"',
        f'updated: "{now_str}"',
        'category: "인사이트"',
        'tags: ["연대기", "회고", "의사결정", "Chronicle"]',
        f'period: "{label}"',
        f'period_range: "{date_range}"',
        "---",
        "",
        f"# [연대기] {label} 의사결정·관심사 회고",
        "",
        "> [!ABSTRACT]",
        f"> **대상 기간**: {date_range} | 총 **{summary['total_events']}건**의 활동(의사결정/변경 이력 **{summary['decision_count']}건** · 진화 문서 **{summary['active_notes_count']}건**).",
        f"> **핵심 집중 영역**: `{top_cat}` ({cat_totals.get(top_cat, 0)}건) | **상승 관심사**: {rising_txt}.",
        "> 본 리포트는 `## 📝 변경 이력`, `_LOG.md`, `past/` 스냅샷, Git/3D 시간축 데이터를 자동 집계해 생성되었습니다.",
        "",
        "---",
        "",
        "## 1. 기간 요약 & 핵심 지표",
        "",
        "| 지표 | 건수 |",
        "| :--- | :---: |",
        f"| 총 타임라인 이벤트 | {summary['total_events']} |",
        f"| 의사결정 · 변경 이력 (`## 📝 변경 이력` + 사유 포함) | {summary['decision_count']} |",
        f"| 위키 활동 로그 (`_LOG.md`) | {summary['wiki_log_count']} |",
        f"| 과거 아카이브 스냅샷 (`past/`) | {summary['past_snapshot_count']} |",
        f"| AI 제안 판단 기록 (`proposals/`) | {summary.get('proposal_audit_count', 0)} |",
        f"| Git / 3D 그래프 시간축 커밋 | {summary['git_event_count']} |",
        f"| 기간 내 진화한 문서 수 | {summary['active_notes_count']} |",
        "",
        "---",
        "",
        "## 2. 관심사 변화 추이 (월별 · 카테고리 · 키워드)",
        "",
    ]

    monthly: list[dict[str, Any]] = data.get("monthly_trends") or []
    if monthly:
        preferred = list(config.get_vault_categories())
        present = {c for m in monthly for c in m["by_category"]}
        all_cats = [c for c in preferred if c in present] + sorted(c for c in present if c not in preferred)
        if not all_cats:
            all_cats = sorted({c for m in monthly for c in m["by_category"]})
        header = "| 월 | 총계 | " + " | ".join(all_cats) + " | 주요 태그 |"
        sep = "| :--- | :---: | " + " | ".join(":---:" for _ in all_cats) + " | :--- |"
        lines.extend([header, sep])
        for m in monthly:
            row_vals = " | ".join(str(m["by_category"].get(c, 0)) for c in all_cats)
            tag_txt = ", ".join(f"`#{t['tag']}`" for t in m.get("top_tags", [])[:4]) or "-"
            lines.append(f"| {m['month']} | {m['total_events']} | {row_vals} | {tag_txt} |")
        lines.append("")
    else:
        lines.extend(["해당 기간의 월별 활동 데이터가 없습니다.", ""])

    if shifts.get("compared"):
        lines.append(f"### 변화 비교 ({shifts['early_label']} → {shifts['late_label']})")
        rc = ", ".join(f"**{c['category']}** ({c['early_pct']}% → {c['late_pct']}%, +{c['delta_pct']}%p)" for c in shifts.get("rising_categories", []))
        cc = ", ".join(f"**{c['category']}** ({c['early_pct']}% → {c['late_pct']}%, {c['delta_pct']}%p)" for c in shifts.get("cooling_categories", []))
        rt = ", ".join(f"`#{t['tag']}` (+{t['delta']})" for t in shifts.get("rising_tags", []))
        ft = ", ".join(f"`#{t['tag']}` ({t['delta']})" for t in shifts.get("fading_tags", []))
        lines.append(f"- **비중 상승 카테고리**: {rc or '없음'}")
        lines.append(f"- **비중 감소 카테고리**: {cc or '없음'}")
        lines.append(f"- **급상승 키워드/태그**: {rt or '없음'}")
        lines.append(f"- **관심 감소 키워드/태그**: {ft or '없음'}")
        lines.append("")

    lines.extend(["---", "", "## 3. 가장 많이 진화한 핵심 문서", ""])
    evolved: list[dict[str, Any]] = data.get("top_evolved_notes") or []
    if evolved:
        lines.extend([
            "| 문서 | 카테고리 | 개정/이벤트 | 최근 기록일 | 최근 사유 |",
            "| :--- | :---: | :---: | :---: | :--- |",
        ])
        for n in evolved:
            stem = Path(n["path"]).stem if n.get("path") else n["title"]
            link = f"[[{stem}]]" if n.get("path") else n["title"]
            reason_clean = str(n.get("latest_reason") or "-").replace("|", "/").replace("\n", " ")[:70]
            lines.append(f"| {link} | {n['category']} | {n['revision_count']} | {n['latest_date']} | {reason_clean} |")
        lines.append("")
    else:
        lines.extend(["해당 기간에 진화 기록이 있는 문서가 없습니다.", ""])

    events: list[dict[str, Any]] = data.get("events") or []
    decision_events = [ev for ev in events if ev["source"] in ("changelog", "wiki_log", "proposal_audit")]
    lines.extend(["---", "", "## 4. 주요 의사결정 연대기", ""])
    if decision_events:
        for ev in decision_events[:60]:
            if ev["source"] == "changelog":
                src_badge = "변경 이력"
            elif ev["source"] == "proposal_audit":
                src_badge = "제안 판단"
            else:
                src_badge = "위키 로그"
            if ev.get("path"):
                stem = Path(ev["path"]).stem
                target = f"[[{stem}]]"
            else:
                target = ev.get("title") or ev.get("label") or "위키"
            detail = str(ev.get("summary") or ev.get("label") or "").replace("\n", " ")
            lines.append(f"- **{ev['date']}** `[{src_badge}]` {target} — {detail}")
        lines.append("")
    else:
        lines.extend(["해당 기간의 의사결정/변경 이력 기록이 없습니다.", ""])

    past_events = [ev for ev in events if ev["source"] == "past"]
    lines.extend(["---", "", "## 5. 아카이브·전환 기록 (`past/`)", ""])
    if past_events:
        for ev in past_events[:40]:
            detail = str(ev.get("summary") or ev.get("label") or "스냅샷 보관").replace("\n", " ")
            lines.append(f"- **{ev['date']}** `{ev.get('title')}` — {detail}")
        lines.append("")
    else:
        lines.extend(["해당 기간의 `past/` 아카이브 기록이 없습니다.", ""])

    lines.extend([
        "---",
        "",
        "## 📝 변경 이력",
        f"- **{now_str[:10]}**: Stratum Chronicle 자동 회고 생성 (`{label}`, 이벤트 {summary['total_events']}건 집계).",
        "",
    ])
    return "\n".join(lines)


class ChronicleService:
    """Aggregates decision history and interest shifts across changelog, _LOG.md, past/, and Git/3D timeline."""

    def __init__(self, vault_service: VaultService, graph_bridge: GraphBridge) -> None:
        self.vault = vault_service
        self.graph_bridge = graph_bridge

    def build_chronicle(
        self,
        period: str = "all",
        start_date: str = "",
        end_date: str = "",
        category: str = "",
        include_lint: bool = False,
        limit: int = 200,
    ) -> dict[str, Any]:
        start_iso, end_iso, period_label = resolve_period(period, start_date, end_date)
        cat_filter = (category or "").strip()
        if cat_filter in ("전체", "all"):
            cat_filter = ""

        self.vault.ensure_link_index()
        meta_map = self.vault.get_note_meta_map()

        events: list[dict[str, Any]] = []
        changelog_date_paths: set[tuple[str, str]] = set()
        lint_skipped = 0
        evolved_stats: dict[str, dict[str, Any]] = {}

        def _touch_evolved(
            rel_path: str,
            title: str,
            cat: str,
            d_str: str,
            reason: str,
            weight: int = 1,
        ) -> None:
            if not rel_path:
                return
            entry = evolved_stats.get(rel_path)
            if entry is None:
                evolved_stats[rel_path] = {
                    "path": rel_path,
                    "title": title,
                    "category": cat,
                    "revision_count": weight,
                    "latest_date": d_str,
                    "latest_reason": reason,
                }
                return
            entry["revision_count"] += weight
            if d_str >= entry["latest_date"]:
                entry["latest_date"] = d_str
                if reason:
                    entry["latest_reason"] = reason

        # 1) Changelog sections (## 📝 변경 이력)
        for fp in self.vault.iter_vault_files(include_past=False, markdown_only=True):
            if config.is_sensitive_name(fp.name):
                continue
            rel = config.to_rel_posix(fp)
            meta = meta_map.get(rel, {})
            note_cat = str(meta.get("category") or config.infer_category(rel))
            note_title = str(meta.get("title") or fp.stem)
            note_tags = list(meta.get("tags") or [])[:6]
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for d_str, detail in _extract_changelog_entries(raw):
                changelog_date_paths.add((d_str, rel))
                if not _in_range(d_str, start_iso, end_iso):
                    continue
                if cat_filter and note_cat != cat_filter:
                    continue
                events.append({
                    "id": f"cl_{d_str}_{len(events)}",
                    "date": d_str,
                    "source": "changelog",
                    "log_kind": "decision",
                    "path": rel,
                    "title": note_title,
                    "category": note_cat,
                    "color": config.CATEGORY_COLORS.get(note_cat, "#78716c"),
                    "tags": note_tags,
                    "label": "변경 이력",
                    "summary": detail,
                    "is_decision": True,
                })
                _touch_evolved(rel, note_title, note_cat, d_str, detail, weight=1)

        # 2) _LOG.md activity log
        log_fp = config.VAULT_ROOT / "_LOG.md"
        if log_fp.is_file():
            try:
                log_lines = log_fp.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                log_lines = []
            cur_log: dict[str, Any] | None = None

            def _flush_log() -> None:
                nonlocal lint_skipped
                if cur_log is None:
                    return
                if not include_lint and str(cur_log["log_kind"]).lower() == "lint":
                    lint_skipped += 1
                    return
                if not _in_range(cur_log["date"], start_iso, end_iso):
                    return
                if cat_filter and cur_log["category"] != cat_filter:
                    return
                events.append(cur_log)

            for line in log_lines:
                hm = _LOG_HEADER_RE.match(line.strip())
                if hm:
                    _flush_log()
                    d_str = hm.group(1).strip()
                    kind = hm.group(3).strip()
                    title = hm.group(4).strip()
                    is_dec = kind.lower() not in ("lint", "sync")
                    cur_log = {
                        "id": f"log_{d_str}_{len(events)}",
                        "date": d_str,
                        "source": "wiki_log",
                        "log_kind": kind,
                        "path": "_LOG.md",
                        "title": title,
                        "category": "프로젝트" if kind.lower() in ("upgrade", "decision", "feature") else "기타",
                        "color": config.CATEGORY_COLORS.get(
                            "프로젝트" if kind.lower() in ("upgrade", "decision", "feature") else "기타",
                            "#78716c",
                        ),
                        "tags": [kind.lower()] if kind else [],
                        "label": title,
                        "summary": title,
                        "is_decision": is_dec,
                    }
                    continue
                if cur_log is not None:
                    dm = _LOG_DETAIL_RE.match(line)
                    if dm:
                        cur_log["summary"] = dm.group(1).strip()
            _flush_log()

        # 3) past/ archive snapshots
        past_dir = config.VAULT_ROOT / "past"
        if past_dir.is_dir():
            for fp in sorted(past_dir.glob("*.md"), key=lambda p: p.name.lower()):
                if config.is_sensitive_name(fp.name):
                    continue
                try:
                    raw = fp.read_text(encoding="utf-8", errors="replace")
                    fm, body, _ = parse_frontmatter(raw)
                    st = fp.stat()
                except OSError:
                    continue
                pm = _PAST_DATE_RE.match(fp.name)
                fm_arch = str(fm.get("archived_at") or "").strip()
                if pm:
                    d_str = pm.group(1)
                elif len(fm_arch) >= 10 and _ISO_DATE_RE.match(fm_arch[:10]):
                    d_str = fm_arch[:10]
                else:
                    d_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")

                reason = str(fm.get("archive_reason") or "").strip()
                note_cat = str(fm.get("category") or "").strip()
                if note_cat not in config.STANDARD_CATEGORIES:
                    note_cat = "기타"
                if not _in_range(d_str, start_iso, end_iso):
                    continue
                if cat_filter and note_cat != cat_filter:
                    continue

                origin_stem = _strip_past_prefix(fp.stem)
                tags = normalize_tags(fm, body)[:6]
                rel_past = config.to_rel_posix(fp)
                events.append({
                    "id": f"past_{d_str}_{len(events)}",
                    "date": d_str,
                    "source": "past",
                    "log_kind": "archive",
                    "path": rel_past,
                    "title": str(fm.get("title") or origin_stem),
                    "category": note_cat,
                    "color": config.CATEGORY_COLORS.get(note_cat, "#78716c"),
                    "tags": tags,
                    "label": "과거 스냅샷",
                    "summary": reason or "과거 개정판 스냅샷 보관",
                    "is_decision": bool(reason),
                })

        # 4) Git / 3D Graph Y-axis timeline
        try:
            g3d = self.graph_bridge.build_3d_graph()
        except Exception:
            g3d = {"docs": [], "version_nodes": []}
        doc_by_id: dict[str, dict[str, Any]] = {d["doc_id"]: d for d in g3d.get("docs") or []}

        for vn in g3d.get("version_nodes") or []:
            doc_id = str(vn.get("doc_id") or "")
            d_str = str(vn.get("date") or "")
            msg = str(vn.get("commit_msg") or "").strip()
            chash = str(vn.get("commit_hash") or "").strip()
            if not doc_id or not d_str:
                continue
            if chash == "local" or msg in ("", "현재 파일"):
                continue
            if (d_str, doc_id) in changelog_date_paths:
                continue
            if not _in_range(d_str, start_iso, end_iso):
                continue
            doc_info = doc_by_id.get(doc_id, {})
            note_cat = str(doc_info.get("category") or config.infer_category(doc_id))
            if cat_filter and note_cat != cat_filter:
                continue
            note_title = str(doc_info.get("title") or Path(doc_id).stem)
            note_tags = list(doc_info.get("tags") or [])[:6]
            events.append({
                "id": f"git_{d_str}_{chash}_{len(events)}",
                "date": d_str,
                "source": "git_timeline",
                "log_kind": "commit",
                "path": doc_id,
                "title": note_title,
                "category": note_cat,
                "color": config.CATEGORY_COLORS.get(note_cat, "#78716c"),
                "tags": note_tags,
                "label": f"v{vn.get('version_idx', 1)}/{vn.get('version_total', 1)} ({chash})" if chash else "버전 이력",
                "summary": msg,
                "is_decision": False,
            })
            _touch_evolved(doc_id, note_title, note_cat, d_str, msg, weight=1)

        # 5) Decision Audit Trail (accepted/rejected AI proposals)
        proposals_dir = config.PROPOSALS_DIR
        if proposals_dir.is_dir():
            for fp in sorted(proposals_dir.glob("*.json")):
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                p_status = str(rec.get("status") or "")
                if p_status not in ("accepted", "rejected"):
                    continue
                rel = str(rec.get("path") or "").replace("\\", "/").lstrip("/")
                if not rel or config.is_sensitive_name(Path(rel).name):
                    continue
                iso_raw = str(rec.get("decided_at") or rec.get("updated_at") or rec.get("created_at") or "")
                d_str = iso_raw[:10] if len(iso_raw) >= 10 else ""
                if not _in_range(d_str, start_iso, end_iso):
                    continue
                meta = meta_map.get(rel, {})
                note_cat = str(meta.get("category") or config.infer_category(rel))
                if cat_filter and note_cat != cat_filter:
                    continue
                note_title = str(meta.get("title") or Path(rel).stem)
                note_tags = list(meta.get("tags") or [])[:6]
                decided_by = str(rec.get("decided_by") or "")
                if not decided_by:
                    decided_by = "auto" if rec.get("auto_approved") else "user"
                user_modified = bool(rec.get("user_modified", False))
                ue_stats = rec.get("user_edit_stats") if isinstance(rec.get("user_edit_stats"), dict) else {}
                reason = str(rec.get("reason") or "").strip()
                res_note = str(rec.get("resolution_note") or "").strip()
                if p_status == "rejected":
                    verdict = "거절"
                elif user_modified:
                    verdict = f"수정 반영 (+{int(ue_stats.get('added') or 0)}/-{int(ue_stats.get('removed') or 0)})"
                elif decided_by == "auto":
                    verdict = "자동 승인"
                else:
                    verdict = "직접 수락"
                parts = [f"판단: {verdict}"]
                if reason:
                    parts.append(f"제안: {reason}")
                if res_note:
                    parts.append(f"메모: {res_note}")
                summary_txt = " · ".join(parts)
                events.append({
                    "id": f"pa_{rec.get('id', fp.stem)}",
                    "date": d_str,
                    "source": "proposal_audit",
                    "log_kind": "proposal_audit",
                    "path": rel,
                    "title": note_title,
                    "category": note_cat,
                    "color": config.CATEGORY_COLORS.get(note_cat, "#78716c"),
                    "tags": note_tags,
                    "label": f"제안 판단 ({verdict})",
                    "summary": summary_txt,
                    "is_decision": True,
                })
                _touch_evolved(rel, note_title, note_cat, d_str, summary_txt, weight=1)

        # Sort newest first
        source_rank = {"changelog": 0, "proposal_audit": 1, "wiki_log": 2, "past": 3, "git_timeline": 4}
        events.sort(key=lambda e: (e["date"], -source_rank.get(e["source"], 9), e["title"]), reverse=True)

        # Aggregate monthly trends, category totals, and tags
        monthly_map: dict[str, dict[str, Any]] = {}
        category_totals: Counter[str] = Counter()
        global_tags: Counter[str] = Counter()
        source_counts: Counter[str] = Counter()
        decision_count = 0

        for ev in events:
            source_counts[ev["source"]] += 1
            if ev.get("is_decision"):
                decision_count += 1
            cat = str(ev.get("category") or "기타")
            category_totals[cat] += 1
            month = str(ev["date"])[:7]
            mb = monthly_map.setdefault(month, {
                "month": month,
                "total_events": 0,
                "by_category": Counter(),
                "_tag_counts": Counter(),
            })
            mb["total_events"] += 1
            mb["by_category"][cat] += 1
            for tg in ev.get("tags") or []:
                t_clean = str(tg).strip()
                if t_clean:
                    global_tags[t_clean] += 1
                    mb["_tag_counts"][t_clean] += 1

        monthly_raw_list = [monthly_map[m] for m in sorted(monthly_map.keys())]
        interest_shifts = _compute_interest_shifts(monthly_raw_list)
        monthly_trends = [
            {
                "month": m["month"],
                "total_events": m["total_events"],
                "by_category": dict(m["by_category"]),
                "top_tags": [{"tag": tg, "count": cnt} for tg, cnt in m["_tag_counts"].most_common(5)],
            }
            for m in monthly_raw_list
        ]

        top_evolved_notes = sorted(
            evolved_stats.values(),
            key=lambda x: (-x["revision_count"], x["latest_date"], x["title"]),
        )[:8]

        safe_limit = max(1, min(int(limit or 200), 1000))
        summary = {
            "period": period or "all",
            "period_label": period_label,
            "start_date": start_iso,
            "end_date": end_iso,
            "total_events": len(events),
            "decision_count": decision_count,
            "changelog_count": source_counts["changelog"],
            "wiki_log_count": source_counts["wiki_log"],
            "past_snapshot_count": source_counts["past"],
            "proposal_audit_count": source_counts["proposal_audit"],
            "git_event_count": source_counts["git_timeline"],
            "lint_skipped": lint_skipped,
            "active_notes_count": len(evolved_stats),
            "category_totals": dict(category_totals.most_common()),
            "top_tags": [{"tag": t, "count": c} for t, c in global_tags.most_common(12)],
        }

        return {
            "ok": True,
            "summary": summary,
            "monthly_trends": monthly_trends,
            "interest_shifts": interest_shifts,
            "top_evolved_notes": top_evolved_notes,
            "events": events[:safe_limit],
            "truncated": len(events) > safe_limit,
        }

    def generate_retrospective(
        self,
        period: str = "quarter",
        start_date: str = "",
        end_date: str = "",
        category: str = "",
        include_lint: bool = False,
        save_to_vault: bool = False,
        target_path: str = "",
    ) -> dict[str, Any]:
        data = self.build_chronicle(
            period=period,
            start_date=start_date,
            end_date=end_date,
            category=category,
            include_lint=include_lint,
            limit=500,
        )
        markdown = _render_retrospective_markdown(data)
        label = str(data["summary"]["period_label"])
        default_rel = f"인사이트/[연대기] {_safe_filename(label)} 의사결정·관심사 회고.md"
        rel = (target_path or "").strip() or default_rel

        abs_target = config.resolve_vault_path(rel, must_exist=False)
        if abs_target.suffix.lower() != ".md":
            raise ValueError("회고 노트는 .md 확장자여야 합니다.")
        if config.is_sensitive_name(abs_target.name):
            raise PermissionError("Sensitive file path blocked")
        rel_posix = config.to_rel_posix(abs_target)

        saved_path = ""
        if save_to_vault:
            save_res = self.vault.save_note(
                rel_posix,
                markdown,
                record_recovery=True,
                force_snapshot=True,
            )
            saved_path = str(save_res["path"])

        return {
            "ok": True,
            "period_label": label,
            "suggested_path": rel_posix,
            "saved_path": saved_path,
            "saved": bool(saved_path),
            "markdown": markdown,
            "summary": data["summary"],
        }
