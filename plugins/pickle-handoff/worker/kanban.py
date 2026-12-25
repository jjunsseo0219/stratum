"""Pure-Markdown YAML-frontmatter Kanban store for multi-agent handoffs."""

from __future__ import annotations

import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from server import config

ASSIGNEES = ("에이전트 B", "에이전트 A", "사용자")
STATUSES = ("대기", "에이전트 B 진행 중", "에이전트 A 진행 중", "확인 필요", "완료")
AREAS = ("일반", "문서·위키", "프로젝트", "자동화", "기타")
PRIORITIES = ("높음", "보통", "낮음")
BOXES = ("from-gemini", "from-pickle", "done")

FRONTMATTER_RE = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)")
CARD_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{3,80}$")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_slug(title: str, max_len: int = 40) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|\s]+', "_", (title or "").strip()).strip("_")
    return cleaned[:max_len] or "card"


def _pick_valid(val: Any, allowed: tuple[str, ...], default: str) -> str:
    s = str(val or "").strip()
    return s if s in allowed else default


def _normalize_area(val: Any, default: str = "문서·위키") -> str:
    s = str(val or "").strip()
    return s[:40] if s else default


def _choose_box(status: str, assignee: str, explicit_box: str = "", source: str = "gemini") -> str:
    if status == "완료":
        return "done"
    if explicit_box in ("from-gemini", "from-pickle"):
        return explicit_box
    if source == "pickle":
        return "from-pickle"
    if assignee == "에이전트 B" or source == "gemini":
        return "from-gemini"
    return "from-gemini"


def serialize_card_markdown(card: dict[str, Any], body: str = "") -> str:
    fm: dict[str, Any] = {
        "id": card["id"],
        "작업": card["title"],
        "담당": card["assignee"],
        "상태": card["status"],
        "영역": card["area"],
        "우선순위": card["priority"],
        "요약": card.get("summary", ""),
        "관련 링크": card.get("link", ""),
        "마감일": card.get("due_date", ""),
        "box": card["box"],
        "created_at": card["created_at"],
        "updated_at": card["updated_at"],
    }
    dumped = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
    clean_body = (body or "").strip()
    if clean_body:
        return f"---\n{dumped}\n---\n\n{clean_body}\n"
    return f"---\n{dumped}\n---\n"


def parse_card_markdown(fp: Path, box: str) -> dict[str, Any]:
    raw = fp.read_text(encoding="utf-8", errors="replace")
    fm: dict[str, Any] = {}
    body = raw
    m = FRONTMATTER_RE.match(raw)
    if m:
        body = raw[m.end() :].strip()
        try:
            loaded = yaml.safe_load(m.group(1))
            if isinstance(loaded, dict):
                fm = loaded
        except Exception:
            fm = {}
    else:
        body = raw.strip()

    def _get(ko_key: str, en_key: str, default: str = "") -> str:
        val = fm.get(ko_key)
        if val is None or val == "":
            val = fm.get(en_key)
        return str(val).strip() if val is not None else default

    card_id = str(fm.get("id") or fp.stem).strip()
    title = _get("작업", "title", fp.stem)
    assignee = _pick_valid(_get("담당", "assignee", "에이전트 B"), ASSIGNEES, "에이전트 B")
    status = _pick_valid(_get("상태", "status", "대기"), STATUSES, "대기")
    area = _normalize_area(_get("영역", "area", "문서·위키"), "문서·위키")
    priority = _pick_valid(_get("우선순위", "priority", "보통"), PRIORITIES, "보통")
    summary = _get("요약", "summary", "")
    link = _get("관련 링크", "link", "")
    due_date = _get("마감일", "due_date", "")
    created_at = str(fm.get("created_at") or "").strip() or datetime.fromtimestamp(fp.stat().st_ctime).isoformat(timespec="seconds")
    updated_at = str(fm.get("updated_at") or "").strip() or datetime.fromtimestamp(fp.stat().st_mtime).isoformat(timespec="seconds")

    return {
        "id": card_id,
        "title": title,
        "assignee": assignee,
        "status": status,
        "area": area,
        "priority": priority,
        "summary": summary,
        "link": link,
        "due_date": due_date,
        "box": box,
        "body": body,
        "filename": fp.name,
        "file_path": str(fp.resolve()),
        "created_at": created_at,
        "updated_at": updated_at,
    }


class HandoffKanbanStore:
    """Stores 1 handoff card = 1 markdown file under {from-gemini,from-pickle,done}/."""

    @staticmethod
    def schema() -> dict[str, list[str]]:
        return {
            "assignees": list(ASSIGNEES),
            "statuses": list(STATUSES),
            "areas": list(AREAS),
            "priorities": list(PRIORITIES),
            "boxes": list(BOXES),
        }

    def ensure_boxes(self, root: Path | None = None) -> Path:
        base = (root or config.HANDOFF_DIR).resolve()
        for box in BOXES:
            (base / box).mkdir(parents=True, exist_ok=True)
        return base

    def _find_card_file(self, card_id: str) -> tuple[Path, str]:
        if not CARD_ID_RE.match(card_id):
            raise ValueError("Invalid card id")
        base = config.HANDOFF_DIR.resolve()
        for box in BOXES:
            box_dir = base / box
            if not box_dir.is_dir():
                continue
            for fp in box_dir.glob("*.md"):
                try:
                    parsed = parse_card_markdown(fp, box)
                    if parsed["id"] == card_id:
                        return fp, box
                except Exception:
                    continue
        raise FileNotFoundError(f"Handoff card not found: {card_id}")

    def list_cards(self, status: str = "", assignee: str = "", area: str = "") -> list[dict[str, Any]]:
        base = config.HANDOFF_DIR.resolve()
        if not base.is_dir():
            return []
        cards: list[dict[str, Any]] = []
        s_filter = (status or "").strip()
        a_filter = (assignee or "").strip()
        ar_filter = (area or "").strip()

        for box in BOXES:
            box_dir = base / box
            if not box_dir.is_dir():
                continue
            for fp in box_dir.glob("*.md"):
                if fp.name.startswith((".", "_")):
                    continue
                try:
                    card = parse_card_markdown(fp, box)
                except Exception:
                    continue
                if s_filter and card["status"] != s_filter:
                    continue
                if a_filter and card["assignee"] != a_filter:
                    continue
                if ar_filter and card["area"] != ar_filter:
                    continue
                cards.append(card)

        prio_rank = {"높음": 0, "보통": 1, "낮음": 2}
        cards.sort(key=lambda c: (prio_rank.get(c["priority"], 9), c["updated_at"]), reverse=False)
        cards.sort(key=lambda c: c["updated_at"], reverse=True)
        return cards

    def get_card(self, card_id: str) -> dict[str, Any]:
        fp, box = self._find_card_file(card_id)
        return parse_card_markdown(fp, box)

    def create_card(
        self,
        title: str,
        assignee: str = "에이전트 B",
        status: str = "대기",
        area: str = "문서·위키",
        priority: str = "보통",
        summary: str = "",
        link: str = "",
        due_date: str = "",
        body: str = "",
        box: str = "",
        source: str = "gemini",
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("작업 제목(title)은 필수입니다.")

        norm_assignee = _pick_valid(assignee, ASSIGNEES, "에이전트 B")
        norm_status = _pick_valid(status, STATUSES, "대기")
        norm_area = _normalize_area(area, "문서·위키")
        norm_priority = _pick_valid(priority, PRIORITIES, "보통")
        target_box = _choose_box(norm_status, norm_assignee, explicit_box=box, source=source)

        base = self.ensure_boxes()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        card_id = f"ho_{stamp}_{uuid.uuid4().hex[:6]}"
        now = _now_iso()

        card: dict[str, Any] = {
            "id": card_id,
            "title": clean_title,
            "assignee": norm_assignee,
            "status": norm_status,
            "area": norm_area,
            "priority": norm_priority,
            "summary": (summary or "").strip(),
            "link": (link or "").strip(),
            "due_date": (due_date or "").strip(),
            "box": target_box,
            "created_at": now,
            "updated_at": now,
        }
        fname = f"{card_id}_{_safe_slug(clean_title)}.md"
        dest = base / target_box / fname
        tmp = dest.with_suffix(".md.tmp_stratum")
        tmp.write_text(serialize_card_markdown(card, body), encoding="utf-8", newline="\n")
        os.replace(tmp, dest)
        return parse_card_markdown(dest, target_box)

    def update_card(self, card_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        fp, cur_box = self._find_card_file(card_id)
        existing = parse_card_markdown(fp, cur_box)

        next_title = str(updates.get("title") or updates.get("작업") or existing["title"]).strip() or existing["title"]
        next_assignee = _pick_valid(updates.get("assignee") or updates.get("담당") or existing["assignee"], ASSIGNEES, existing["assignee"])
        next_status = _pick_valid(updates.get("status") or updates.get("상태") or existing["status"], STATUSES, existing["status"])
        next_area = _normalize_area(updates.get("area") or updates.get("영역") or existing["area"], existing["area"])
        next_priority = _pick_valid(updates.get("priority") or updates.get("우선순위") or existing["priority"], PRIORITIES, existing["priority"])
        next_summary = str(updates["summary"] if "summary" in updates else existing["summary"]).strip()
        next_link = str(updates["link"] if "link" in updates else existing["link"]).strip()
        next_due = str(updates["due_date"] if "due_date" in updates else existing["due_date"]).strip()

        next_body = str(updates["body"]) if "body" in updates and updates["body"] is not None else existing["body"]
        append_note = str(updates.get("append_note") or "").strip()
        if append_note:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
            line = f"- **{stamp}**: {append_note}"
            next_body = f"{next_body.rstrip()}\n{line}" if next_body.strip() else line

        explicit_box = str(updates.get("box") or "").strip()
        if next_status == "완료":
            target_box = "done"
        elif explicit_box in ("from-gemini", "from-pickle"):
            target_box = explicit_box
        elif cur_box == "done":
            target_box = "from-gemini"
        else:
            target_box = cur_box

        base = self.ensure_boxes()
        dest = base / target_box / fp.name
        updated_card: dict[str, Any] = {
            "id": existing["id"],
            "title": next_title,
            "assignee": next_assignee,
            "status": next_status,
            "area": next_area,
            "priority": next_priority,
            "summary": next_summary,
            "link": next_link,
            "due_date": next_due,
            "box": target_box,
            "created_at": existing["created_at"],
            "updated_at": _now_iso(),
        }
        tmp = dest.with_suffix(".md.tmp_stratum")
        tmp.write_text(serialize_card_markdown(updated_card, next_body), encoding="utf-8", newline="\n")
        os.replace(tmp, dest)
        if fp.resolve() != dest.resolve() and fp.exists():
            try:
                fp.unlink()
            except OSError:
                shutil.move(str(fp), str(dest))
        return parse_card_markdown(dest, target_box)

    def delete_card(self, card_id: str) -> dict[str, Any]:
        fp, _ = self._find_card_file(card_id)
        fp.unlink()
        return {"ok": True, "id": card_id}
