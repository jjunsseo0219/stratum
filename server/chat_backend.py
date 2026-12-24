"""ChatBackend protocol, RAG context adapter, and JSONL chat log helpers for Stratum."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Literal, Protocol, runtime_checkable

from .rag_bridge import RagBridge

ChatRole = Literal["user", "assistant", "system", "tool"]
ChatEventType = Literal["token", "citation", "proposal", "error", "done"]


@dataclass
class ChatCitation:
    index: int
    path: str
    title: str
    section: str = ""
    line: int = 0
    snippet: str = ""
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatCitation:
        return cls(
            index=int(data.get("index", 0)),
            path=str(data.get("path", "")),
            title=str(data.get("title", "")),
            section=str(data.get("section", "")),
            line=int(data.get("line", 0) or 0),
            snippet=str(data.get("snippet", "")),
            score=float(data.get("score", 0.0) or 0.0),
        )


@dataclass
class ChatContextScope:
    folders: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    explicit_paths: list[str] = field(default_factory=list)
    open_tab_paths: list[str] = field(default_factory=list)
    include_past: bool = False
    top_k: int = 6

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatContextScope:
        return cls(
            folders=[str(x) for x in (data.get("folders") or [])],
            tags=[str(x) for x in (data.get("tags") or [])],
            explicit_paths=[str(x) for x in (data.get("explicit_paths") or [])],
            open_tab_paths=[str(x) for x in (data.get("open_tab_paths") or [])],
            include_past=bool(data.get("include_past", False)),
            top_k=max(1, min(int(data.get("top_k", 6) or 6), 20)),
        )


@dataclass
class ChatMessage:
    id: str
    role: ChatRole
    content: str
    created_at: str
    citations: list[ChatCitation] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
            "citations": [c.to_dict() for c in self.citations],
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatMessage:
        return cls(
            id=str(data.get("id", "")),
            role=data.get("role", "user"),
            content=str(data.get("content", "")),
            created_at=str(data.get("created_at", "")),
            citations=[ChatCitation.from_dict(c) for c in (data.get("citations") or [])],
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class ChatStreamEvent:
    type: ChatEventType
    delta: str = ""
    citation: ChatCitation | None = None
    proposal_id: str = ""
    error: str = ""
    done: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "delta": self.delta,
            "proposal_id": self.proposal_id,
            "error": self.error,
            "done": self.done,
        }
        if self.citation is not None:
            payload["citation"] = self.citation.to_dict()
        return payload


@runtime_checkable
class ChatBackend(Protocol):
    """Contract implemented by chat-gemini-cli, SDK, or local Ollama plugins."""

    backend_id: str
    display_name: str

    def stream_chat(
        self,
        session_id: str,
        prompt: str,
        context_chunks: list[dict[str, Any]],
        scope: ChatContextScope,
    ) -> AsyncIterator[ChatStreamEvent]:
        ...

    def abort(self, session_id: str) -> None:
        ...

    def health(self) -> dict[str, Any]:
        ...


class RagContextAdapter:
    """Isolates RAG retrieval and scope filtering from chat backend implementations."""

    def __init__(self, rag_bridge: RagBridge) -> None:
        self.rag_bridge = rag_bridge

    def retrieve_context(
        self,
        query: str,
        scope: ChatContextScope | None = None,
    ) -> tuple[list[dict[str, Any]], list[ChatCitation]]:
        active_scope = scope or ChatContextScope()
        norm_folders = [f.replace("\\", "/").strip("/") + "/" for f in active_scope.folders if f.strip()]
        norm_explicit = [p.replace("\\", "/").lstrip("/") for p in active_scope.explicit_paths if p.strip()]
        norm_open_tabs = [p.replace("\\", "/").lstrip("/") for p in active_scope.open_tab_paths if p.strip()]
        norm_tags = {t.lower().lstrip("#") for t in active_scope.tags if t.strip()}

        selected: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        def _append_direct_note(rel_in: str, label: str) -> None:
            if not rel_in or rel_in in seen_paths:
                return
            try:
                note = self.rag_bridge.vault.read_note(rel_in)
            except Exception:
                return
            rel = str(note.get("path") or rel_in).replace("\\", "/").lstrip("/")
            if rel in seen_paths:
                return
            seen_paths.add(rel)
            body = str(note.get("body") or note.get("content") or "").strip()
            snippet = body[:500]
            selected.append({
                "path": rel,
                "title": str(note.get("title") or rel),
                "matched_section": label,
                "matched_chunk": snippet,
                "summary": str(note.get("summary") or snippet[:240]),
                "line": 1,
                "score": 1.0,
            })

        # 1. Always inject explicit @mentions first (independent of folder/tag filters)
        for rel in norm_explicit:
            _append_direct_note(rel, "@멘션")
            if len(selected) >= active_scope.top_k:
                break

        # 2. Inject currently open tabs next
        if len(selected) < active_scope.top_k:
            for rel in norm_open_tabs:
                _append_direct_note(rel, "열린 탭")
                if len(selected) >= active_scope.top_k:
                    break

        # 3. Fill remaining slots with Hybrid RRF search hits
        if len(selected) < active_scope.top_k:
            res = self.rag_bridge.search_notes(
                query=query,
                mode="hybrid",
                category="",
                top_k=max(active_scope.top_k * 3, 15),
                use_graph=True,
                include_past=active_scope.include_past,
            )
            raw_hits = list(res.get("results") or [])
            for hit in raw_hits:
                rel = str(hit.get("path") or "").replace("\\", "/").lstrip("/")
                if not rel or rel in seen_paths:
                    continue
                if norm_folders and not any(rel.startswith(prefix) for prefix in norm_folders):
                    continue
                if norm_tags:
                    hit_tags = {str(t).lower().lstrip("#") for t in (hit.get("tags") or [])}
                    if not (hit_tags & norm_tags):
                        continue
                seen_paths.add(rel)
                selected.append(hit)
                if len(selected) >= active_scope.top_k:
                    break

        chunks: list[dict[str, Any]] = []
        citations: list[ChatCitation] = []
        for idx, hit in enumerate(selected[: active_scope.top_k], start=1):
            rel = str(hit.get("path") or "")
            title = str(hit.get("title") or rel)
            section = str(hit.get("matched_section") or "")
            snippet = str(hit.get("matched_chunk") or hit.get("summary") or "")
            line = int(hit.get("line") or 0)
            score = float(hit.get("rrf_score") or hit.get("similarity") or hit.get("score") or 0.0)
            citations.append(
                ChatCitation(
                    index=idx,
                    path=rel,
                    title=title,
                    section=section,
                    line=line,
                    snippet=snippet,
                    score=score,
                )
            )
            chunks.append({
                "index": idx,
                "path": rel,
                "title": title,
                "section": section,
                "line": line,
                "snippet": snippet,
                "score": score,
            })

        return chunks, citations


def append_jsonl_event(log_path: Path | str, event_dict: dict[str, Any]) -> None:
    """Append a single UTF-8 JSON object line (serde-compatible JSONL chat log)."""
    fp = Path(log_path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event_dict, ensure_ascii=False, separators=(",", ":")) + "\n"
    with fp.open("a", encoding="utf-8", newline="\n") as f:
        f.write(line)


def read_jsonl_events(log_path: Path | str) -> list[dict[str, Any]]:
    """Read UTF-8 JSONL chat log lines safely, skipping blank lines."""
    fp = Path(log_path)
    if not fp.is_file():
        return []
    events: list[dict[str, Any]] = []
    for raw_line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return events
