"""Zero-maintenance background automation worker and risk-based auto-approval gate for Stratum."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .proposals import ConflictError
from .vault_service import parse_frontmatter

DEFAULT_AUTOMATION_CONFIG: dict[str, Any] = {
    "enabled": True,
    "poll_interval_sec": 5.0,
    "settle_sec": 2.5,
    "auto_process_exam": True,
    "auto_process_office": True,
    "auto_approve_exams": False,
    "auto_exam_use_cli": False,
    "office_default_category": "converted",
    "office_render_pdf": True,
    "auto_approve_low_risk_proposals": True,
    "auto_approve_new_notes": True,
    "max_auto_approve_new_note_lines": 200,
    "max_auto_approve_added_lines": 120,
    "max_auto_approve_removed_lines": 5,
    "max_auto_approve_per_note_per_hour": 3,
    "protected_folders": [],
}

PROTECTED_FRONTMATTER_KEYS = (
    "title",
    "status",
    "review_status",
    "category",
    "source_sha256",
    "archived_at",
)

IGNORED_TEMP_EXTS = {
    ".tmp",
    ".part",
    ".crdownload",
    ".download",
    ".tmp_stratum",
}

EXAM_ALLOWED_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".webp")

_FM_RE = re.compile(r"^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clamp_float(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _clamp_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _normalize_folders(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    out: list[str] = []
    for item in val:
        cleaned = str(item or "").replace("\\", "/").strip().strip("/")
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def normalize_automation_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    cat = str(src.get("office_default_category") or DEFAULT_AUTOMATION_CONFIG["office_default_category"]).strip()
    valid_cats = set(config.get_vault_categories()) | {str(DEFAULT_AUTOMATION_CONFIG["office_default_category"])}
    if cat not in valid_cats:
        cat = str(DEFAULT_AUTOMATION_CONFIG["office_default_category"])
    return {
        "enabled": bool(src["enabled"]) if "enabled" in src else bool(DEFAULT_AUTOMATION_CONFIG["enabled"]),
        "poll_interval_sec": _clamp_float(
            src.get("poll_interval_sec"),
            float(DEFAULT_AUTOMATION_CONFIG["poll_interval_sec"]),
            1.0,
            300.0,
        ),
        "settle_sec": _clamp_float(
            src.get("settle_sec"),
            float(DEFAULT_AUTOMATION_CONFIG["settle_sec"]),
            0.0,
            60.0,
        ),
        "auto_process_exam": (
            bool(src["auto_process_exam"])
            if "auto_process_exam" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["auto_process_exam"])
        ),
        "auto_process_office": (
            bool(src["auto_process_office"])
            if "auto_process_office" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["auto_process_office"])
        ),
        "auto_approve_exams": (
            bool(src["auto_approve_exams"])
            if "auto_approve_exams" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["auto_approve_exams"])
        ),
        "auto_exam_use_cli": (
            bool(src["auto_exam_use_cli"])
            if "auto_exam_use_cli" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["auto_exam_use_cli"])
        ),
        "office_default_category": cat,
        "office_render_pdf": (
            bool(src["office_render_pdf"])
            if "office_render_pdf" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["office_render_pdf"])
        ),
        "auto_approve_low_risk_proposals": (
            bool(src["auto_approve_low_risk_proposals"])
            if "auto_approve_low_risk_proposals" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["auto_approve_low_risk_proposals"])
        ),
        "auto_approve_new_notes": (
            bool(src["auto_approve_new_notes"])
            if "auto_approve_new_notes" in src
            else bool(DEFAULT_AUTOMATION_CONFIG["auto_approve_new_notes"])
        ),
        "max_auto_approve_new_note_lines": _clamp_int(
            src.get("max_auto_approve_new_note_lines"),
            int(DEFAULT_AUTOMATION_CONFIG["max_auto_approve_new_note_lines"]),
            0,
            2000,
        ),
        "max_auto_approve_added_lines": _clamp_int(
            src.get("max_auto_approve_added_lines"),
            int(DEFAULT_AUTOMATION_CONFIG["max_auto_approve_added_lines"]),
            0,
            2000,
        ),
        "max_auto_approve_removed_lines": _clamp_int(
            src.get("max_auto_approve_removed_lines"),
            int(DEFAULT_AUTOMATION_CONFIG["max_auto_approve_removed_lines"]),
            0,
            500,
        ),
        "max_auto_approve_per_note_per_hour": _clamp_int(
            src.get("max_auto_approve_per_note_per_hour"),
            int(DEFAULT_AUTOMATION_CONFIG["max_auto_approve_per_note_per_hour"]),
            1,
            50,
        ),
        "protected_folders": _normalize_folders(src.get("protected_folders")),
    }


def _is_ignored_inbox_file(fp: Path, allowed_exts: set[str]) -> bool:
    name = fp.name
    if name.startswith((".", "_", "~$")) or name.lower() == "desktop.ini":
        return True
    ext = fp.suffix.lower()
    if ext in IGNORED_TEMP_EXTS:
        return True
    if ext not in allowed_exts:
        return True
    if config.is_sensitive_name(name):
        return True
    try:
        if fp.stat().st_size <= 0:
            return True
    except OSError:
        return True
    return False


def _folder_matches(rel_posix: str, protected_folders: list[str]) -> bool:
    norm_rel = rel_posix.replace("\\", "/").lstrip("/")
    if "/" not in norm_rel:
        return False
    parent = norm_rel.rsplit("/", 1)[0]
    parent_low = parent.lower()
    for folder in protected_folders:
        f_low = folder.replace("\\", "/").strip().strip("/").lower()
        if not f_low:
            continue
        if parent_low == f_low or parent_low.startswith(f_low + "/"):
            return True
    return False


def classify_proposal_risk(record: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    """Deterministically classify a proposal into low / medium / high risk."""
    cfg = normalize_automation_config(policy)
    rel = str(record.get("path") or "").replace("\\", "/").lstrip("/")
    basename = Path(rel).name
    base_content = str(record.get("base_content") or "")
    base_sha = str(record.get("base_sha256") or "")
    proposed_content = str(record.get("proposed_content") or "")
    stats = record.get("stats") if isinstance(record.get("stats"), dict) else {}
    added = int(stats.get("added") or 0)
    removed = int(stats.get("removed") or 0)
    truncated = bool(record.get("truncated", False))
    require_review = bool(record.get("require_review", False))
    is_new_note = base_sha == "" and base_content == ""

    high_reasons: list[str] = []
    if basename.startswith("_"):
        high_reasons.append("메타/허브 문서는 자동 승인 제외")
    if config.is_sensitive_path(rel):
        high_reasons.append("민감 파일 차단")
    if not proposed_content.strip():
        high_reasons.append("빈 내용 덮어쓰기 차단")
    if truncated:
        high_reasons.append("대규모 변경(Diff 절단)")
    if not is_new_note and _FM_RE.match(base_content) and not _FM_RE.match(proposed_content):
        high_reasons.append("프론트매터 제거 감지")
    if not is_new_note:
        base_fm, _, base_has_fm = parse_frontmatter(base_content)
        prop_fm, _, prop_has_fm = parse_frontmatter(proposed_content)
        if base_has_fm or prop_has_fm:
            changed_keys = [k for k in PROTECTED_FRONTMATTER_KEYS if base_fm.get(k) != prop_fm.get(k)]
            if changed_keys:
                high_reasons.append(f"핵심 프론트매터 속성 변경 감지: {', '.join(changed_keys)}")
    if not is_new_note and base_content and removed > 0:
        total_base_lines = max(1, len(base_content.splitlines()))
        if (removed / total_base_lines) > 0.30:
            high_reasons.append("기존 내용 30% 초과 삭제")

    if high_reasons:
        return {"risk_level": "high", "reasons": high_reasons, "auto_approvable": False}

    medium_reasons: list[str] = []
    if require_review:
        medium_reasons.append("요청자가 수동 검수 지정")
    if _folder_matches(rel, cfg["protected_folders"]):
        medium_reasons.append("보호 폴더 대상")
    if is_new_note:
        new_lines = max(added, len(proposed_content.splitlines()))
        if not cfg["auto_approve_new_notes"]:
            medium_reasons.append("신규 노트 자동 승인 비활성")
        elif new_lines > cfg["max_auto_approve_new_note_lines"]:
            medium_reasons.append(
                f"신규 노트 자동 승인 줄 수 초과 ({new_lines} > {cfg['max_auto_approve_new_note_lines']})"
            )
    else:
        if removed > cfg["max_auto_approve_removed_lines"] or added > cfg["max_auto_approve_added_lines"]:
            medium_reasons.append(f"변경량 임계값 초과 (+{added}/-{removed})")

    if medium_reasons:
        return {"risk_level": "medium", "reasons": medium_reasons, "auto_approvable": False}

    reason_text = "신규 일반 노트 생성" if is_new_note else f"소규모/추가 위주 수정 (+{added}/-{removed})"
    auto_approvable = bool(cfg["enabled"] and cfg["auto_approve_low_risk_proposals"])
    return {"risk_level": "low", "reasons": [reason_text], "auto_approvable": auto_approvable}


class AutomationService:
    """Runs background inbox scanning/processing and low-risk proposal auto-approval."""

    def __init__(
        self,
        vault_service: Any,
        rag_bridge: Any,
        graph_bridge: Any,
        plugin_loader: Any,
        proposal_store: Any,
        inbox_service: Any,
        exam_service: Any,
        office_service: Any,
        vault_watcher: Any,
    ) -> None:
        self.vault_service = vault_service
        self.rag_bridge = rag_bridge
        self.graph_bridge = graph_bridge
        self.plugin_loader = plugin_loader
        self.proposal_store = proposal_store
        self.inbox_service = inbox_service
        self.exam_service = exam_service
        self.office_service = office_service
        self.vault_watcher = vault_watcher

        self._lock = threading.Lock()
        self._cycle_lock = asyncio.Lock()
        self._seen_files: dict[str, tuple[int, int, float]] = {}
        self._task: asyncio.Task[None] | None = None
        self._last_run_at = ""
        self._last_cycle: dict[str, Any] = {}

    def reset_runtime_state(self) -> None:
        with self._lock:
            self._seen_files.clear()
            self._last_run_at = ""
            self._last_cycle = {}

    def get_config(self) -> dict[str, Any]:
        cfg_file = config.AUTOMATION_CONFIG_FILE
        if not cfg_file.is_file():
            return dict(DEFAULT_AUTOMATION_CONFIG)
        try:
            parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
            return normalize_automation_config(parsed)
        except Exception:
            return dict(DEFAULT_AUTOMATION_CONFIG)

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cur = self.get_config()
            merged = {**cur, **(patch if isinstance(patch, dict) else {})}
            normalized = normalize_automation_config(merged)
            cfg_file = config.AUTOMATION_CONFIG_FILE
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = cfg_file.with_suffix(cfg_file.suffix + ".tmp_stratum")
            tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
            os.replace(tmp, cfg_file)
            return normalized

    def _append_event(
        self,
        kind: str,
        target: str,
        detail: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ev: dict[str, Any] = {
            "ts": _now_iso(),
            "kind": kind,
            "target": target,
            "detail": detail,
        }
        if extra:
            ev.update(extra)
        log_file = config.AUTOMATION_LOG_FILE
        try:
            with self._lock:
                log_file.parent.mkdir(parents=True, exist_ok=True)
                with log_file.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return ev

    def list_recent_events(self, limit: int = 25) -> tuple[list[dict[str, Any]], dict[str, int]]:
        stats: dict[str, int] = {
            "proposal_auto_approved": 0,
            "proposal_held": 0,
            "exam_analyzed": 0,
            "exam_auto_approved": 0,
            "office_converted": 0,
            "error": 0,
        }
        log_file = config.AUTOMATION_LOG_FILE
        if not log_file.is_file():
            return [], stats
        events: list[dict[str, Any]] = []
        try:
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return [], stats
        for line in lines:
            raw = line.strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
            except Exception:
                continue
            if not isinstance(parsed, dict):
                continue
            kind = str(parsed.get("kind") or "")
            if kind in stats:
                stats[kind] += 1
            events.append(parsed)
        events.reverse()
        return events[: max(1, min(int(limit or 25), 200))], stats

    def _is_plugin_enabled(self, plugin_id: str) -> bool:
        try:
            p = self.plugin_loader.get_plugin(plugin_id)
            return bool(p.get("valid") and p.get("enabled"))
        except Exception:
            return False

    def _discover_stable_files(
        self,
        target_dir: Path,
        allowed_exts: tuple[str, ...],
        settle_sec: float,
        force_immediate: bool,
    ) -> list[Path]:
        if not target_dir.is_dir():
            return []
        norm_exts = {e.lower() for e in allowed_exts}
        now_mono = time.monotonic()
        prefix = str(target_dir.resolve()) + os.sep
        live_keys: set[str] = set()
        ready: list[Path] = []

        try:
            entries = sorted(target_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return []

        for entry in entries:
            if not entry.is_file():
                continue
            if _is_ignored_inbox_file(entry, norm_exts):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            key = str(entry.resolve())
            live_keys.add(key)
            sig = (st.st_size, st.st_mtime_ns)
            with self._lock:
                prev = self._seen_files.get(key)
                if prev is None or prev[0] != sig[0] or prev[1] != sig[1]:
                    self._seen_files[key] = (sig[0], sig[1], now_mono)
                    first_stable = now_mono
                else:
                    first_stable = prev[2]

            if force_immediate or settle_sec <= 0 or (now_mono - first_stable) >= settle_sec:
                ready.append(entry)

        with self._lock:
            stale = [k for k in self._seen_files if k.startswith(prefix) and k not in live_keys]
            for k in stale:
                self._seen_files.pop(k, None)

        return ready

    def _recent_auto_approve_usage(self, rel_path: str, window_sec: float = 3600.0) -> tuple[int, int, int]:
        """Return (count, added_lines, removed_lines) auto-approved for rel_path within window_sec."""
        target_low = rel_path.replace("\\", "/").lstrip("/").lower()
        now_ts = time.time()
        count = 0
        total_added = 0
        total_removed = 0
        proposals_dir = config.PROPOSALS_DIR
        if not proposals_dir.is_dir():
            return 0, 0, 0
        for fp in proposals_dir.glob("*.json"):
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if rec.get("status") != "accepted" or not rec.get("auto_approved"):
                continue
            rec_path = str(rec.get("path") or "").replace("\\", "/").lstrip("/").lower()
            if rec_path != target_low:
                continue
            iso = str(rec.get("decided_at") or rec.get("updated_at") or "")
            if not iso:
                continue
            try:
                ts = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
            except Exception:
                continue
            if (now_ts - ts) <= window_sec:
                count += 1
                st = rec.get("stats") if isinstance(rec.get("stats"), dict) else {}
                total_added += int(st.get("added") or 0)
                total_removed += int(st.get("removed") or 0)
        return count, total_added, total_removed

    def evaluate_proposal(self, proposal_id: str) -> dict[str, Any]:
        cfg = self.get_config()
        record = self.proposal_store.get_proposal(proposal_id)
        risk = classify_proposal_risk(record, cfg)
        risk_level = risk["risk_level"]
        reasons: list[str] = list(risk["reasons"])
        auto_approvable = bool(risk["auto_approvable"])

        if auto_approvable:
            rel_check = str(record.get("path") or "")
            stats = record.get("stats") if isinstance(record.get("stats"), dict) else {}
            cur_added = int(stats.get("added") or 0)
            cur_removed = int(stats.get("removed") or 0)
            recent_cnt, recent_added, recent_removed = self._recent_auto_approve_usage(rel_check)
            max_cnt = int(cfg["max_auto_approve_per_note_per_hour"])
            max_added_budget = max(int(cfg["max_auto_approve_added_lines"]) * 2, int(cfg["max_auto_approve_added_lines"]))
            max_removed_budget = int(cfg["max_auto_approve_removed_lines"])
            if (
                recent_cnt >= max_cnt
                or (recent_removed + cur_removed) > max_removed_budget
                or (recent_added + cur_added) > max_added_budget
            ):
                auto_approvable = False
                risk_level = "medium"
                reasons.append(
                    f"시간당 자동 승인 누적 예산 초과 (최근 {recent_cnt}/{max_cnt}회, +{recent_added + cur_added}/-{recent_removed + cur_removed})"
                )

        updated_rec = self.proposal_store.update_record(
            proposal_id,
            {
                "risk_level": risk_level,
                "risk_reasons": reasons,
                "risk_evaluated": True,
            },
        )
        rel = str(updated_rec["path"])

        if auto_approvable:
            note = f"auto-approved ({'; '.join(reasons)})" if reasons else "auto-approved"
            try:
                acc_res = self.proposal_store.accept_proposal(
                    proposal_id,
                    force=False,
                    auto_approved=True,
                    resolution_note=note,
                    decided_by="auto",
                    note=note,
                )
                summary = acc_res["proposal"]
                self.graph_bridge.invalidate()
                self.rag_bridge.schedule_incremental_sync(rel)
                self.vault_watcher.broadcast("proposal_updated", summary)
                self.vault_watcher.broadcast("vault_changed", {"added": [], "removed": [], "modified": [rel]})
                ev = self._append_event(
                    "proposal_auto_approved",
                    rel,
                    "; ".join(reasons) if reasons else "저위험 자동 승인",
                    {"proposal_id": proposal_id, "risk_level": risk_level},
                )
                self.vault_watcher.broadcast("automation_event", ev)
                return {
                    "ok": True,
                    "auto_approved": True,
                    "risk_level": risk_level,
                    "reasons": reasons,
                    "proposal": summary,
                }
            except ConflictError:
                held_rec = self.proposal_store.update_record(
                    proposal_id,
                    {
                        "risk_level": risk_level,
                        "risk_reasons": [*reasons, "원본 변경 충돌"],
                        "resolution_note": "충돌로 자동 승인 보류",
                    },
                )
                summary = self.proposal_store.to_summary(held_rec)
                ev = self._append_event(
                    "proposal_held",
                    rel,
                    "충돌로 자동 승인 보류",
                    {"proposal_id": proposal_id, "risk_level": risk_level},
                )
                self.vault_watcher.broadcast("automation_event", ev)
                return {
                    "ok": True,
                    "auto_approved": False,
                    "conflict": True,
                    "risk_level": risk_level,
                    "reasons": list(summary["risk_reasons"]),
                    "proposal": summary,
                }

        summary = self.proposal_store.to_summary(updated_rec)
        ev = self._append_event(
            "proposal_held",
            rel,
            "; ".join(reasons) if reasons else "수동 검수 대기",
            {"proposal_id": proposal_id, "risk_level": risk_level},
        )
        self.vault_watcher.broadcast("automation_event", ev)
        return {
            "ok": True,
            "auto_approved": False,
            "risk_level": risk_level,
            "reasons": reasons,
            "proposal": summary,
        }

    def run_cycle_sync(self, force_immediate: bool = False) -> dict[str, Any]:
        cfg = self.get_config()
        now_iso = _now_iso()
        if not cfg["enabled"] and not force_immediate:
            result: dict[str, Any] = {
                "ok": True,
                "skipped": True,
                "reason": "automation disabled",
                "ran_at": now_iso,
            }
            with self._lock:
                self._last_run_at = now_iso
                self._last_cycle = result
            return result

        settle_sec = float(cfg["settle_sec"])
        exams_submitted = 0
        exams_analyzed = 0
        exams_auto_approved = 0
        office_submitted = 0
        office_converted = 0
        proposals_auto_approved = 0
        proposals_held = 0
        errors = 0

        # 1) Exam inbox auto-processing
        if cfg["auto_process_exam"] and self._is_plugin_enabled("exam-analyzer"):
            exam_dir = config.INBOX_DIR.resolve() / "exam"
            stable_exams = self._discover_stable_files(exam_dir, EXAM_ALLOWED_EXTS, settle_sec, force_immediate)
            for fp in stable_exams:
                try:
                    sub = self.inbox_service.submit_file(str(fp), plugin_id="exam-analyzer", copy_to_inbox=False)
                    if not sub.get("duplicate"):
                        exams_submitted += 1
                        self.vault_watcher.broadcast("inbox_submitted", sub["item"])
                except Exception as exc:
                    errors += 1
                    self._append_event("error", str(fp.name), f"exam 등록 실패: {exc}")

            for item in self.inbox_service.list_items("queued", "exam-analyzer"):
                item_id = str(item.get("id") or "")
                fname = str(item.get("filename") or item_id)
                try:
                    res = self.exam_service.analyze_item(
                        item_id,
                        allow_cli=bool(cfg.get("auto_exam_use_cli", False)),
                    )
                    exams_analyzed += 1
                    updated = res["item"]
                    note_path = str(updated.get("output_note_path") or "")
                    pdf_path = str(updated.get("compressed_pdf_path") or "")
                    if note_path:
                        self.graph_bridge.invalidate()
                        self.rag_bridge.schedule_incremental_sync(note_path)
                        self.vault_watcher.broadcast("exam_analyzed", updated)
                        self.vault_watcher.broadcast(
                            "vault_changed",
                            {"added": [p for p in (note_path, pdf_path) if p], "removed": [], "modified": []},
                        )
                    ev = self._append_event(
                        "exam_analyzed",
                        fname,
                        note_path or "시험지 분석 완료",
                        {"item_id": item_id},
                    )
                    self.vault_watcher.broadcast("automation_event", ev)

                    if cfg["auto_approve_exams"]:
                        app_res = self.exam_service.approve_item(item_id)
                        exams_auto_approved += 1
                        app_note = str(app_res.get("note_path") or "")
                        if app_note:
                            self.graph_bridge.invalidate()
                            self.rag_bridge.schedule_incremental_sync(app_note)
                            self.vault_watcher.broadcast(
                                "vault_changed",
                                {"added": [], "removed": [], "modified": [app_note]},
                            )
                        self.vault_watcher.broadcast("exam_updated", app_res["item"])
                        ev_app = self._append_event(
                            "exam_auto_approved",
                            fname,
                            "자동 확정 완료",
                            {"item_id": item_id},
                        )
                        self.vault_watcher.broadcast("automation_event", ev_app)
                except Exception as exc:
                    errors += 1
                    try:
                        self.inbox_service.update_item(
                            item_id,
                            {
                                "status": "error",
                                "last_error": str(exc),
                                "error_count": int(item.get("error_count") or 0) + 1,
                            },
                        )
                    except Exception:
                        pass
                    ev_err = self._append_event("error", fname, f"시험지 분석 실패: {exc}", {"item_id": item_id})
                    self.vault_watcher.broadcast("automation_event", ev_err)

        # 2) Office inbox auto-processing
        if cfg["auto_process_office"] and self._is_plugin_enabled("office-converter"):
            office_dir = config.INBOX_DIR.resolve() / "office"
            allowed_office = tuple(self.office_service.supported_extensions())
            stable_office = self._discover_stable_files(office_dir, allowed_office, settle_sec, force_immediate)
            for fp in stable_office:
                try:
                    sub = self.inbox_service.submit_file(str(fp), plugin_id="office-converter", copy_to_inbox=False)
                    if not sub.get("duplicate"):
                        office_submitted += 1
                        self.vault_watcher.broadcast("inbox_submitted", sub["item"])
                except Exception as exc:
                    errors += 1
                    self._append_event("error", str(fp.name), f"office 등록 실패: {exc}")

            for item in self.inbox_service.list_items("queued", "office-converter"):
                item_id = str(item.get("id") or "")
                fname = str(item.get("filename") or item_id)
                try:
                    res = self.office_service.convert_item(
                        item_id,
                        category=str(cfg["office_default_category"]),
                        render_pdf=bool(cfg["office_render_pdf"]),
                    )
                    office_converted += 1
                    updated = res["item"]
                    note_path = str(updated.get("output_note_path") or "")
                    pdf_path = str(updated.get("compressed_pdf_path") or "")
                    if note_path:
                        self.graph_bridge.invalidate()
                        self.rag_bridge.schedule_incremental_sync(note_path)
                        self.vault_watcher.broadcast("office_converted", updated)
                        self.vault_watcher.broadcast(
                            "vault_changed",
                            {"added": [p for p in (note_path, pdf_path) if p], "removed": [], "modified": []},
                        )
                    ev = self._append_event(
                        "office_converted",
                        fname,
                        note_path or "문서 변환 완료",
                        {"item_id": item_id},
                    )
                    self.vault_watcher.broadcast("automation_event", ev)
                except Exception as exc:
                    errors += 1
                    try:
                        self.inbox_service.update_item(
                            item_id,
                            {
                                "status": "error",
                                "last_error": str(exc),
                                "error_count": int(item.get("error_count") or 0) + 1,
                            },
                        )
                    except Exception:
                        pass
                    ev_err = self._append_event("error", fname, f"문서 변환 실패: {exc}", {"item_id": item_id})
                    self.vault_watcher.broadcast("automation_event", ev_err)

        # 3) Sweep offline-queued pending proposals that were never evaluated
        if cfg["auto_approve_low_risk_proposals"]:
            pending_recs = self.proposal_store.list_proposals("pending", include_content=True)
            for rec in pending_recs:
                if rec.get("require_review") or rec.get("risk_evaluated"):
                    continue
                pid = str(rec.get("id") or "")
                if not pid:
                    continue
                try:
                    ev_res = self.evaluate_proposal(pid)
                    if ev_res.get("auto_approved"):
                        proposals_auto_approved += 1
                    else:
                        proposals_held += 1
                except Exception as exc:
                    errors += 1
                    ev_err = self._append_event("error", str(rec.get("path") or pid), f"제안 평가 실패: {exc}")
                    self.vault_watcher.broadcast("automation_event", ev_err)

        cycle_result: dict[str, Any] = {
            "ok": True,
            "skipped": False,
            "ran_at": now_iso,
            "exams_submitted": exams_submitted,
            "exams_analyzed": exams_analyzed,
            "exams_auto_approved": exams_auto_approved,
            "office_submitted": office_submitted,
            "office_converted": office_converted,
            "proposals_auto_approved": proposals_auto_approved,
            "proposals_held": proposals_held,
            "errors": errors,
        }
        processed_total = (
            exams_analyzed
            + exams_auto_approved
            + office_converted
            + proposals_auto_approved
            + proposals_held
            + errors
        )
        if processed_total > 0:
            self.vault_watcher.broadcast(
                "automation_event",
                {
                    "ts": now_iso,
                    "kind": "cycle_summary",
                    "target": "automation",
                    "detail": (
                        f"시험지 {exams_analyzed} · 문서 {office_converted} · "
                        f"자동승인 {proposals_auto_approved} · 보류 {proposals_held}"
                    ),
                },
            )
        with self._lock:
            self._last_run_at = now_iso
            self._last_cycle = cycle_result
        return cycle_result

    async def run_cycle(self, force_immediate: bool = False) -> dict[str, Any]:
        async with self._cycle_lock:
            return await asyncio.to_thread(self.run_cycle_sync, force_immediate)

    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if os.environ.get("STRATUM_AUTOMATION_WORKER", "1").strip() == "0":
            return
        if self.is_running():
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                cfg = self.get_config()
                interval = float(cfg.get("poll_interval_sec") or 5.0)
                if cfg.get("enabled"):
                    await self.run_cycle(force_immediate=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                interval = 5.0
            await asyncio.sleep(max(1.0, interval))

    def status(self, limit: int = 25) -> dict[str, Any]:
        events, stats = self.list_recent_events(limit=limit)
        with self._lock:
            last_run_at = self._last_run_at
            last_cycle = dict(self._last_cycle)
        return {
            "ok": True,
            "config": self.get_config(),
            "worker_running": self.is_running(),
            "last_run_at": last_run_at,
            "last_cycle": last_cycle,
            "stats": stats,
            "recent_events": events,
        }
