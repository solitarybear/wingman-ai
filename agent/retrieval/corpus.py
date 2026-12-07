"""Knowledge-base corpus loading and section-level chunking.

Every markdown document under ``knowledge_base/{runbooks,postmortems,error_codes}``
starts with a small front-matter block::

    ---
    id: RB-DB-001
    type: runbook
    title: Database Connection Pool Exhaustion
    fault_type: db_pool_exhaustion
    services: order-service, checkout-service
    ---

and is split into one chunk per ``## `` section. Chunk IDs are stable and
human-readable (``RB-DB-001#symptoms``) so the labelled evaluation set can refer
to them directly.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_KB_DIR = os.path.join(REPO_ROOT, "knowledge_base")
DOC_SUBDIRS = ("runbooks", "postmortems", "error_codes")

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SECTION_SPLIT = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    doc_type: str
    title: str
    section: str
    content: str
    fault_type: str
    services: tuple = field(default_factory=tuple)

    @property
    def text(self) -> str:
        """Text that is indexed by every retriever (title + section give context to short sections)."""
        return f"{self.title} — {self.section}\n{self.content}"

    @property
    def citation(self) -> str:
        return f"[{self.doc_id}] {self.title} — {self.section}"

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["services"] = list(self.services)
        d["citation"] = self.citation
        return d


@dataclass(frozen=True)
class Document:
    doc_id: str
    doc_type: str
    title: str
    fault_type: str
    services: tuple
    path: str
    chunks: tuple


def _parse_front_matter(raw: str) -> Dict[str, str]:
    meta: Dict[str, str] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta


def parse_document(path: str) -> Document:
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()

    m = _FRONT_MATTER.match(text)
    if not m:
        raise ValueError(f"{path}: missing front matter")
    meta = _parse_front_matter(m.group(1))
    for required in ("id", "type", "title", "fault_type"):
        if not meta.get(required):
            raise ValueError(f"{path}: front matter is missing '{required}'")

    body = text[m.end():]
    services = tuple(s.strip() for s in meta.get("services", "").split(",") if s.strip())

    headers = list(_SECTION_SPLIT.finditer(body))
    if not headers:
        raise ValueError(f"{path}: document has no '## ' sections")

    chunks: List[Chunk] = []
    seen = set()
    for i, h in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(body)
        content = body[h.end():end].strip()
        section = h.group(1).strip()
        chunk_id = f"{meta['id']}#{slugify(section)}"
        if chunk_id in seen:
            raise ValueError(f"{path}: duplicate section '{section}'")
        seen.add(chunk_id)
        if not content:
            continue
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                doc_id=meta["id"],
                doc_type=meta["type"],
                title=meta["title"],
                section=section,
                content=content,
                fault_type=meta["fault_type"],
                services=services,
            )
        )

    return Document(
        doc_id=meta["id"],
        doc_type=meta["type"],
        title=meta["title"],
        fault_type=meta["fault_type"],
        services=services,
        path=path,
        chunks=tuple(chunks),
    )


@dataclass(frozen=True)
class Corpus:
    documents: tuple
    chunks: tuple

    @property
    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for c in self.chunks:
            h.update(c.chunk_id.encode())
            h.update(c.content_hash.encode())
        return h.hexdigest()[:16]

    def chunk(self, chunk_id: str) -> Optional[Chunk]:
        return self._index().get(chunk_id)

    def _index(self) -> Dict[str, Chunk]:
        # Small corpus: build on demand, cache on the instance.
        idx = getattr(self, "_idx_cache", None)
        if idx is None:
            idx = {c.chunk_id: c for c in self.chunks}
            object.__setattr__(self, "_idx_cache", idx)
        return idx

    def stats(self) -> Dict:
        by_type: Dict[str, int] = {}
        for d in self.documents:
            by_type[d.doc_type] = by_type.get(d.doc_type, 0) + 1
        return {
            "documents": len(self.documents),
            "chunks": len(self.chunks),
            "documents_by_type": by_type,
            "fault_types": sorted({d.fault_type for d in self.documents}),
            "fingerprint": self.fingerprint,
        }


def load_corpus(kb_dir: str = DEFAULT_KB_DIR) -> Corpus:
    docs: List[Document] = []
    for sub in DOC_SUBDIRS:
        folder = os.path.join(kb_dir, sub)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.endswith(".md"):
                docs.append(parse_document(os.path.join(folder, name)))

    ids = [d.doc_id for d in docs]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"Duplicate document ids in knowledge base: {sorted(dupes)}")

    chunks = tuple(c for d in docs for c in d.chunks)
    return Corpus(documents=tuple(docs), chunks=chunks)


@lru_cache(maxsize=1)
def default_corpus() -> Corpus:
    return load_corpus(DEFAULT_KB_DIR)
