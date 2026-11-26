"""Puts the engine's parts together for the API: the store, the models, ingest, search and ask.

The routes in `app.py` only translate HTTP to calls on `EngineService` and back. Everything
that touches the store or a model is here, so it can be read (and tested) without HTTP.

Every heavy part can be handed in from outside (`store`, `embedder`, `reranker`,
`client_factory`). That is how the tests run it with an in-memory database, a stand-in
embedder and a scripted model, and how the web service will hand in its own store later.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from prooflayer.agent import AgentTrace, QueryPlanner, run_agent
from prooflayer.api.errors import ApiError, not_found
from prooflayer.api.schemas import IngestStage, IngestStatus, SearchMode, Workflow
from prooflayer.api.settings import ApiSettings
from prooflayer.chunk import StructureChunker
from prooflayer.generate import OpenAICompatibleClient, QuoteGenerator
from prooflayer.generate.client import DEFAULT_BASE_URL, DEFAULT_MODEL
from prooflayer.ids import document_id_for, sha256_hex
from prooflayer.ingest import parse_bytes
from prooflayer.interfaces import Chunker, Embedder, Reranker, Retriever
from prooflayer.models import Answer, SearchFilter, utcnow
from prooflayer.pipeline import answer_question
from prooflayer.retrieve import (
    HybridRetriever,
    KeywordRetriever,
    ModelNotInstalled,
    OnnxCrossEncoderReranker,
    OnnxEmbedder,
    RerankingRetriever,
    VectorRetriever,
    reranker_status,
    text_to_embed,
)
from prooflayer.verify import RuleVerifier

log = logging.getLogger("prooflayer.api")

# The kinds of file the parsers can read, as the upload endpoint names them.
ACCEPTED_CONTENT = ["application/pdf", "application/xml", "text/plain"]

# First bytes of common files that are NOT accepted. Only used to say in the error what the
# file looks like; anything with a zero byte or that is not UTF-8 is refused anyway.
_KNOWN_BINARY = (
    (b"\x89PNG", "a PNG image"),
    (b"\xff\xd8\xff", "a JPEG image"),
    (b"GIF8", "a GIF image"),
    (b"PK\x03\x04", "a ZIP archive (a .docx or .xlsx file is one)"),
    (b"\x1f\x8b", "a gzip archive"),
    (b"\xd0\xcf\x11\xe0", "an old Microsoft Office file"),
)
_ANSWER_ID = re.compile(r"ans_[0-9a-f]{16}")
# How many finished ingest records are remembered. They live in memory only.
_INGESTS_KEPT = 1000


def detect_media_type(data: bytes) -> str:
    """What kind of file these bytes are, from the bytes alone.

    The file NAME is never looked at: a name is whatever the sender typed. The order of the
    checks is the same as in `prooflayer.ingest.parser_for`, so the kind named here is the kind
    the parser will treat it as.
    """
    if not data.strip():
        raise ApiError(400, "empty_file", "The file is empty.")
    start = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n")
    if start.startswith(b"%PDF-"):
        return "application/pdf"
    for signature, name in _KNOWN_BINARY:
        if start.startswith(signature):
            raise ApiError(
                415,
                "unsupported_media_type",
                f"The file looks like {name}. Accepted: PDF, XML, UTF-8 text.",
            )
    try:
        # A zero byte does not occur in text; and text that is not UTF-8 would be stored as
        # wrong characters, which is worse than refusing it.
        if b"\x00" in data:
            raise ValueError("zero byte")
        data.decode("utf-8")
    except ValueError:
        raise ApiError(
            415,
            "unsupported_media_type",
            "The file is neither a PDF nor UTF-8 text. Accepted: PDF, XML, UTF-8 text.",
        ) from None
    return "application/xml" if start.startswith(b"<") else "text/plain"


def clean_source_name(name: str | None) -> str:
    """A file name fit to store and show: no folders, no control characters, not too long."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:200] or "upload"


class EngineService:
    def __init__(
        self,
        settings: ApiSettings,
        *,
        store: Any = None,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        client_factory: Callable[[], Any] | None = None,
        chunker: Chunker | None = None,
    ) -> None:
        self.settings = settings
        self._owns_store = store is None
        self.store = store if store is not None else self._open_store(settings)
        self.backend = type(self.store).__name__.removesuffix("Store").lower()
        self._embedder = embedder
        self._reranker = reranker
        # A new client for every question: the client counts its calls and tokens, and the
        # generator reads what ONE answer cost from those counters. Two requests sharing a
        # client at the same moment would be charged for each other's tokens.
        self._client_factory = client_factory or OpenAICompatibleClient
        self.chunker = chunker or StructureChunker()
        # A lock is a "one at a time" token. Requests run on several threads; the lock stops
        # two of them from loading the same model twice or changing the ingest table together.
        self._lock = threading.Lock()
        self._ingests: dict[str, IngestStatus] = {}

    @staticmethod
    def _open_store(settings: ApiSettings) -> Any:
        if settings.database_url:
            from prooflayer.store.postgres import PostgresStore

            return PostgresStore(settings.database_url)
        from prooflayer.store import SqliteStore

        settings.data_dir.mkdir(parents=True, exist_ok=True)
        return SqliteStore(settings.sqlite_path)

    def close(self) -> None:
        if self._owns_store:
            self.store.close()

    # ---------------------------------------------------------------------- the models

    def embedder(self) -> Embedder:
        """The embedding model, loaded the first time it is needed (it takes a second or two)."""
        with self._lock:
            if self._embedder is None:
                try:
                    self._embedder = OnnxEmbedder()
                except (ModelNotInstalled, ImportError) as error:
                    raise ApiError(
                        503,
                        "embedder_unavailable",
                        f"The embedding model is not installed on this server: {error}. "
                        "Keyword search still works.",
                    ) from error
            return self._embedder

    def reranker(self) -> Reranker:
        with self._lock:
            if self._reranker is None:
                try:
                    self._reranker = OnnxCrossEncoderReranker()
                except (ModelNotInstalled, ImportError) as error:
                    raise ApiError(
                        503,
                        "reranker_unavailable",
                        f"The reranker model is not installed on this server: {error}. "
                        "Send the search again with rerank set to false.",
                    ) from error
            return self._reranker

    def embedder_health(self) -> tuple[str, str, str]:
        """(status, name, detail) without loading anything."""
        if self._embedder is not None:
            return "loaded", self._embedder.name, ""
        try:
            from prooflayer.retrieve import MODEL_REPO, hf_snapshot

            hf_snapshot(MODEL_REPO)
        except (ModelNotInstalled, ImportError) as error:
            return "unavailable", "", str(error)
        return "not_loaded", MODEL_REPO, "loads on the first vector search or ingest"

    def retriever(self, mode: SearchMode, *, rerank: bool = False) -> Retriever:
        keyword = KeywordRetriever(self.store, self.store.keyword_index)
        if mode is SearchMode.keyword:
            found: Retriever = keyword
        else:
            vector = VectorRetriever(self.store, self.store.vector_index, self.embedder())
            found = vector if mode is SearchMode.vector else HybridRetriever([keyword, vector])
        return RerankingRetriever(found, self.reranker()) if rerank else found

    # -------------------------------------------------------------------------- ingest

    def start_ingest(
        self, data: bytes, *, source_name: str | None, collection: str
    ) -> IngestStatus:
        """Check the bytes and make the record. Raises `ApiError` for a file that is refused.
        The work itself is `run_ingest`, which the route runs now or in the background."""
        media_type = detect_media_type(data)
        digest = sha256_hex(data)
        status = IngestStatus(
            ingest_id=f"ing_{uuid.uuid4().hex[:16]}",
            status=IngestStage.queued,
            document_id=document_id_for(collection, digest),
            collection=collection,
            source_name=clean_source_name(source_name),
            media_type=media_type,
            size_bytes=len(data),
            sha256=digest,
            created_at=utcnow(),
        )
        with self._lock:
            self._ingests[status.ingest_id] = status
            finished = [
                key
                for key, value in self._ingests.items()
                if value.status in (IngestStage.done, IngestStage.failed)
            ]
            # A dict keeps the order things were put in, so the first keys are the oldest.
            for key in finished[: max(0, len(finished) - _INGESTS_KEPT)]:
                del self._ingests[key]
        return status

    def _set(self, ingest_id: str, **changes: Any) -> IngestStatus:
        with self._lock:
            status = self._ingests[ingest_id].model_copy(update=changes)
            self._ingests[ingest_id] = status
            return status

    def run_ingest(self, ingest_id: str, data: bytes, title: str | None = None) -> IngestStatus:
        """Parse, chunk, save, embed. Never raises: a failure ends as status `failed`."""
        status = self.get_ingest(ingest_id)
        warnings: list[str] = []
        try:
            self._set(ingest_id, status=IngestStage.parsing)
            document = parse_bytes(
                data, source_name=status.source_name, collection=status.collection
            )
            if title:
                document = document.model_copy(update={"title": title})

            self._set(ingest_id, status=IngestStage.chunking, pages=len(document.pages))
            chunks = self.chunker.chunk(document)
            if not chunks:
                raise ValueError("no text was found in the file")

            # Saving also writes the keyword index, in the same transaction as the rows.
            self._set(ingest_id, status=IngestStage.saving, chunks=len(chunks))
            self.store.save_document(document, chunks)

            self._set(ingest_id, status=IngestStage.embedding)
            vectors = 0
            try:
                embedder = self.embedder()
            except ApiError as error:
                # The document is still saved and found by keyword search. Said, not hidden.
                warnings.append(f"no vectors were made: {error.message}")
            else:
                texts = [text_to_embed(c.heading_path, c.text) for c in chunks]
                self.store.vector_index.add(
                    chunks, embedder.embed(texts, role="passage"), collection=status.collection
                )
                vectors = len(chunks)
            return self._set(
                ingest_id,
                status=IngestStage.done,
                document_id=document.document_id,
                vectors=vectors,
                warnings=warnings,
                finished_at=utcnow(),
            )
        except Exception as error:  # noqa: BLE001  (any failure must end as a status, see below)
            # This may run after the response has gone out (a background ingest). Nobody is
            # left to catch an exception there, so every failure is written into the record.
            log.exception("ingest %s failed", ingest_id)
            message = str(error) if isinstance(error, ValueError) else type(error).__name__
            return self._set(
                ingest_id,
                status=IngestStage.failed,
                error=message or type(error).__name__,
                finished_at=utcnow(),
            )

    def get_ingest(self, ingest_id: str) -> IngestStatus:
        with self._lock:
            status = self._ingests.get(ingest_id)
        if status is None:
            raise not_found("ingest", ingest_id)
        return status

    def list_ingests(self) -> list[IngestStatus]:
        with self._lock:
            return sorted(self._ingests.values(), key=lambda s: s.created_at, reverse=True)

    def ingests_running(self) -> int:
        final = (IngestStage.done, IngestStage.failed)
        with self._lock:
            return sum(1 for s in self._ingests.values() if s.status not in final)

    def read_registered(self, relative: str) -> tuple[bytes, str]:
        """The bytes of a file below the register folder, and its name."""
        root = self.settings.register_root
        if root is None:
            raise ApiError(
                403,
                "register_disabled",
                "Registering a file by path is switched off on this server "
                "(PROOFLAYER_API_REGISTER_ROOT is not set).",
            )
        root = root.resolve()
        # `resolve()` follows every ".." and every symbolic link, so what is compared is the
        # real place of the file. Without it "../../etc/passwd" would read outside the folder.
        target = (root / relative).resolve()
        if not target.is_relative_to(root):
            raise ApiError(400, "path_outside_root", "The path leaves the register folder.")
        if not target.is_file():
            raise ApiError(404, "file_not_found", "There is no such file in the register folder.")
        limit = self.settings.max_upload_bytes
        if target.stat().st_size > limit:
            raise too_large(limit)
        return target.read_bytes(), target.name

    # ----------------------------------------------------------------------------- ask

    def ask(
        self,
        question: str,
        *,
        workflow: Workflow,
        search_mode: SearchMode,
        top_k: int,
        where: SearchFilter,
        keep_partial: bool,
        max_extra_rounds: int,
    ) -> tuple[Answer, float]:
        started = time.monotonic()
        retriever = self.retriever(search_mode)
        client = self._client_factory()
        try:
            generator, verifier = QuoteGenerator(client), RuleVerifier()
            if workflow is Workflow.pipeline:
                answer = answer_question(
                    question,
                    retriever=retriever,
                    generator=generator,
                    verifier=verifier,
                    top_k=top_k,
                    where=where,
                    keep_partial=keep_partial,
                    store=self.store,
                )
            else:
                result = run_agent(
                    question,
                    retriever=retriever,
                    generator=generator,
                    verifier=verifier,
                    planner=QueryPlanner(client),
                    top_k=top_k,
                    where=where,
                    keep_partial=keep_partial,
                    max_extra_rounds=max_extra_rounds,
                    store=self.store,
                )
                answer = result.answer
                self._save_trace(result.trace)
        finally:
            close = getattr(client, "close", None)
            if close is not None:
                close()
        return answer, time.monotonic() - started

    def _trace_path(self, answer_id: str) -> Path | None:
        # The id becomes part of a file name. Only the exact shape the engine makes is let
        # through, so an "id" such as "../../something" can never name a file.
        if not _ANSWER_ID.fullmatch(answer_id):
            return None
        return self.settings.trace_dir / f"{answer_id}.json"

    def _save_trace(self, trace: AgentTrace) -> None:
        path = self._trace_path(trace.answer_id)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written under another name first and then renamed: a reader never sees half a file.
        temporary = path.with_suffix(".json.part")
        temporary.write_text(trace.model_dump_json(indent=1), encoding="utf-8")
        os.replace(temporary, path)

    def has_trace(self, answer_id: str) -> bool:
        path = self._trace_path(answer_id)
        return path is not None and path.is_file()

    def get_trace(self, answer_id: str) -> AgentTrace:
        path = self._trace_path(answer_id)
        if path is None or not path.is_file():
            raise not_found("trace", answer_id)
        return AgentTrace.model_validate_json(path.read_text(encoding="utf-8"))

    # -------------------------------------------------------------------------- health

    def llm_settings(self) -> tuple[str, str]:
        env = os.environ
        return (
            (env.get("PROOFLAYER_LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/"),
            env.get("PROOFLAYER_LLM_MODEL") or DEFAULT_MODEL,
        )

    def reranker_line(self) -> str:
        if self._reranker is not None:
            return f"INSTALLED: {self._reranker.name} (loaded)"
        return reranker_status()


def too_large(limit: int) -> ApiError:
    return ApiError(413, "file_too_large", f"The file is larger than the limit of {limit} bytes.")
