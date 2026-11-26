"""The worker: a separate process that takes jobs from the queue and runs them through the engine.

    python -m prooflayer_cloud worker          run until stopped (Ctrl-C or SIGTERM)
    python -m prooflayer_cloud worker --once   run every job that is due now, then stop

The web process only RECORDS work (a row in `jobs`). Parsing a PDF or asking a model can take
minutes, and a web request that waits minutes is a broken web request. So the slow part
happens here, and the browser asks "is it done yet?" (`GET /v1/jobs/{id}`).

What one job is:

    ingest   read the uploaded file, parse it, cut it into chunks, save them (which also
             writes the keyword index), make and save the vectors
    ask      find passages in the owner's documents, let the model draft claims with quotes,
             check every quote against the source, store the answer

How a job can end, and who decides:

    done        the handler returned; result and state are written in one transaction
    failed      `PermanentJobError` (trying again cannot help: the file is not a document),
                or any other error once the tries are used up
    queued      any other error with tries left: tried again later, each wait twice as long
    cancelled   the owner cancelled it, or deleted its document. The worker notices at its
                next sign of life, stops, and removes what it had already saved

Any number of these processes may run together: `CloudDb.claim_job` gives a job to one only.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from prooflayer import tracing
from prooflayer.api.schemas import SearchMode, Workflow
from prooflayer.api.service import EngineService
from prooflayer.api.settings import ApiSettings
from prooflayer.generate import OpenAICompatibleClient
from prooflayer.generate.client import LLMError
from prooflayer.ids import sha256_hex
from prooflayer.ingest import parse_bytes
from prooflayer.interfaces import Embedder
from prooflayer.models import AbstainReason, SearchFilter
from prooflayer.retrieve import ModelNotInstalled, OnnxEmbedder, text_to_embed
from prooflayer_cloud import telemetry
from prooflayer_cloud.db import CloudDb, Row
from prooflayer_cloud.model_client import CIRCUIT_OPEN, SERVER_KINDS, CircuitBreaker, GuardedClient
from prooflayer_cloud.settings import CloudSettings
from prooflayer_cloud.storage import upload_path

log = logging.getLogger("prooflayer_cloud.worker")


class PermanentJobError(Exception):
    """The job failed in a way that trying again cannot fix. The message is shown to the owner."""


class RetryableJobError(Exception):
    """The job failed because of something that may pass (the model server is down)."""


class JobLost(Exception):
    """The job is no longer this worker's: it was cancelled or the sweeper took it back."""


def collection_of(owner_id: str) -> str:
    """The engine collection that holds one user's documents, and nobody else's.

    The engine makes a document's id from its collection and its bytes, so two users who
    upload the same PDF get two engine documents, and every search of the worker names the
    owner's collection: a passage of another user cannot come back from it.
    """
    return f"user-{owner_id}"


# What the OWNER is told when a model call failed. The error itself names the model server's
# address and may quote its reply (which can hold a key the server echoed back): that goes to
# the worker's log, never into a row a user can read.
_PUBLIC = {
    "transport": "The model server could not be reached.",
    "timeout": "The model server did not answer in time.",
    "other": "The model server refused the request. That is a fault in how the service is "
    "set up, not in your question.",
}
# Model failures that are NOT an answer: the job is tried again instead of storing them.
_NOT_AN_ANSWER = SERVER_KINDS | {CIRCUIT_OPEN, "other"}


def public_message(error: LLMError) -> str:
    return getattr(error, "public", None) or _PUBLIC.get(error.kind, "The model call failed.")


def utc_now() -> datetime:
    return datetime.now(UTC)


class Worker:
    def __init__(
        self,
        db: CloudDb,
        settings: CloudSettings,
        *,
        store: Any = None,
        embedder: Embedder | None = None,
        client_factory: Callable[[], Any] | None = None,
        breaker: CircuitBreaker | None = None,
        clock: Callable[[], datetime] = utc_now,
        name: str | None = None,
    ) -> None:
        """`store`, `embedder`, `client_factory` and `clock` are handed in by the tests (a
        stand-in embedder, a scripted model, a clock that can be moved). Left out, the real
        ones are used: the engine's PostgreSQL store in the service's database, the ONNX
        embedder, and the engine's model client set up from `PROOFLAYER_LLM_*`."""
        self.db = db
        self.settings = settings
        self.clock = clock
        self.name = name or f"{socket.gethostname()}:{os.getpid()}"
        self._owns_store = store is None
        if store is None:
            from prooflayer.store.postgres import PostgresStore

            store = PostgresStore(settings.database_url)
        self.store = store
        self._embedder = embedder
        self._embedder_missing = ""
        self._client_factory = client_factory or OpenAICompatibleClient
        # ONE breaker for the life of the process, shared by every job: that is what lets
        # the tenth job learn from the failures of the first three.
        self.breaker = breaker or CircuitBreaker(
            settings.breaker_failures, settings.breaker_reset_s
        )
        self._last_client: GuardedClient | None = None
        # Engine document ids saved by a job in progress, so `_clean_up` knows what to remove.
        self._saved: dict[str, str] = {}
        # The engine's own wiring for "ask" (retriever, generator, verifier, agent) is reused
        # as it is; only the model client is wrapped.
        self.engine = EngineService(
            ApiSettings(data_dir=settings.data_dir / "engine"),
            store=store,
            embedder=embedder,
            client_factory=self._guarded_client,
        )

    def close(self) -> None:
        if self._owns_store:
            self.store.close()

    # ------------------------------------------------------------------ the loop

    def run_once(self) -> Row | None:
        """Take one due job and run it to an end state. None when no job is due."""
        job = self.db.claim_job(self.name, self.clock())
        if job is None:
            return None
        # One trace per try of a job. Everything below (the stages of an ingest, the search,
        # every model call) becomes a span inside it, and each span is marked with the owner.
        with telemetry.job_trace(job) as span:
            after = self._run_claimed(job)
            telemetry.end_job(span, after["status"] if after else "gone")
        return after

    def _run_claimed(self, job: Row) -> Row | None:
        log.info(
            "job %s (%s) try %s of %s",
            job["job_id"],
            job["kind"],
            job["attempts"],
            job["max_attempts"],
        )
        handler = self._ingest if job["kind"] == "ingest" else self._ask
        try:
            result = handler(job)
        except JobLost:
            self._lost(job)
        except PermanentJobError as error:
            self._failed(job, str(error), retry=False)
        except Exception as error:  # noqa: BLE001  (a job must END in a state, whatever broke)
            # Nobody is waiting for this function's return value: an exception that escaped
            # would leave the job `running` until the sweeper found it. So every failure is
            # written down. An error we raised ourselves carries a message meant for the
            # owner; anything else is a bug or an outage, and only its type is shown (the
            # full traceback is in the log).
            known = isinstance(error, RetryableJobError)
            if not known:
                log.exception("job %s failed", job["job_id"])
            message = str(error) if known else f"Internal error ({type(error).__name__})."
            self._failed(job, message, retry=True)
        else:
            try:
                written = self.db.finish_job(job["job_id"], job["lock_token"], self.clock(), result)
            except Exception:  # noqa: BLE001  (for example a deadlock with a delete)
                # The work is done and could not be written. The job stays `running`; the
                # sweeper queues it again and the next try redoes it. Crashing here instead
                # would end `worker --once` with a traceback for one unlucky job.
                log.exception("job %s: the result could not be written", job["job_id"])
            else:
                if not written:
                    self._lost(job)
        finally:
            self._saved.pop(job["job_id"], None)
        return self.db.get_job(job["owner_id"], job["job_id"])

    def _failed(self, job: Row, message: str, *, retry: bool) -> None:
        after = self.db.fail_job(
            job["job_id"],
            job["lock_token"],
            self.clock(),
            message,
            retry=retry,
            backoff_base_s=self.settings.job_backoff_base_s,
            backoff_cap_s=self.settings.job_backoff_cap_s,
        )
        if after is None:
            self._lost(job)
            return
        log.info("job %s -> %s: %s", job["job_id"], after["status"], message)
        # Chunks saved by a try that broke later are removed, also when the job will be tried
        # again (the next try saves them again). Left in place, they would outlive a delete
        # or a cancel made while the job waits: no worker is running it then, and the
        # document's record does not name them yet.
        self._drop_saved(job)

    def _lost(self, job: Row) -> None:
        """The job was taken away while this worker ran it. Its result is not written.

        What the worker had already saved is removed when nobody wants it any more: the
        document's record is gone or says `cancelled`. If the job was only swept and queued
        again, the chunks are left: the next try saves the same rows under the same ids.
        """
        log.info("job %s was taken away (cancelled or swept); result discarded", job["job_id"])
        if job["kind"] != "ingest":
            return
        document = self.db.get_document(job["owner_id"], job["subject_id"])
        if document is None or document["status"] == "cancelled":
            self._drop_saved(job)

    def _drop_saved(self, job: Row) -> None:
        saved = self._saved.pop(job["job_id"], None)
        if saved is None:
            return
        engine_id, sha256 = saved
        # The engine's id is made from the owner and the BYTES. So if the owner deleted the
        # document and uploaded the same file again, the new document has the SAME engine
        # id, and removing "what this job saved" would empty a document that is alive.
        # Look first: the same bytes under another record, or under this one and finished,
        # are somebody's chunks now. (Look, then delete: two steps, not one transaction.)
        holder = self.db.document_by_sha256(job["owner_id"], sha256)
        if holder is not None and (
            holder["document_id"] != job["subject_id"] or holder["status"] == "done"
        ):
            return
        self.store.delete_document(engine_id)

    def run_forever(self, stop: threading.Event) -> None:
        """Run jobs until `stop` is set. Sweeps for stuck jobs every `worker_sweep_every_s`."""
        last_sweep = float("-inf")
        while not stop.is_set():
            try:
                if time.monotonic() - last_sweep >= self.settings.worker_sweep_every_s:
                    last_sweep = time.monotonic()
                    for job in self.sweep():
                        log.warning("swept job %s -> %s", job["job_id"], job["status"])
                if self.run_once() is None:
                    stop.wait(self.settings.worker_poll_s)  # idle: sleep, but wake on stop
            except Exception:  # noqa: BLE001  (the database went away: wait, do not die)
                log.exception("the worker loop failed; trying again shortly")
                stop.wait(self.settings.worker_poll_s * 5)

    def sweep(self) -> list[Row]:
        return self.db.sweep_stuck(self.clock(), self.settings.job_stuck_after_s)

    def _beat(self, job: Row, stage: str) -> None:
        """A sign of life before each part of a job; also where a cancel is noticed."""
        if not self.db.heartbeat(job["job_id"], job["lock_token"], self.clock(), stage):
            raise JobLost

    # -------------------------------------------------------------------- ingest

    def embedder(self) -> Embedder | None:
        """The embedding model, loaded at the first ingest. None when it is not installed:
        documents are then saved and found by keyword search, and the document says so."""
        if self._embedder is None and not self._embedder_missing:
            try:
                self._embedder = OnnxEmbedder()
            except (ModelNotInstalled, ImportError) as error:
                self._embedder_missing = str(error)
                log.warning("no embedding model: %s", error)
        return self._embedder

    def _ingest(self, job: Row) -> Row:
        owner_id = job["owner_id"]
        document = self.db.get_document(owner_id, job["subject_id"])
        if document is None:
            raise JobLost
        try:
            data = upload_path(
                self.settings.upload_dir, owner_id, document["sha256"] or ""
            ).read_bytes()
        except (FileNotFoundError, ValueError):
            raise PermanentJobError(
                "The uploaded file is missing from the server's storage. Upload it again."
            ) from None
        if sha256_hex(data) != document["sha256"]:
            # The checksum recorded at upload is checked before the bytes are trusted: a file
            # damaged on disk must not become a document that looks fine.
            raise PermanentJobError(
                "The stored file no longer matches its checksum. Upload it again."
            )

        self._beat(job, "parsing")
        collection = collection_of(owner_id)
        try:
            with tracing.span("ingest.parse", **{"prooflayer.bytes": len(data)}) as current:
                parsed = parse_bytes(
                    data, source_name=document["source_name"], collection=collection
                )
                current.set_attribute("prooflayer.pages", len(parsed.pages))
        except ValueError as error:
            raise PermanentJobError(f"The file could not be read as a document: {error}") from error
        parsed = parsed.model_copy(update={"title": document["title"]})

        self._beat(job, "chunking")
        with tracing.span("ingest.chunk") as current:
            chunks = self.engine.chunker.chunk(parsed)
            current.set_attribute("prooflayer.chunks", len(chunks))
        if not chunks:
            raise PermanentJobError("No text was found in the file.")

        self._beat(job, "saving")
        self._saved[job["job_id"]] = (parsed.document_id, document["sha256"])
        with tracing.span("ingest.save", **{"prooflayer.chunks": len(chunks)}):
            self.store.save_document(parsed, chunks)

        self._beat(job, "embedding")
        vectors = 0
        embedder = self.embedder()
        if embedder is not None:
            texts = [text_to_embed(c.heading_path, c.text) for c in chunks]
            with tracing.span("ingest.embed", **{"prooflayer.chunks": len(chunks)}):
                self.store.vector_index.add(
                    chunks, embedder.embed(texts, role="passage"), collection=collection
                )
            vectors = len(chunks)
        self._beat(job, "finishing")
        return {
            "engine_document_id": parsed.document_id,
            "pages": len(parsed.pages),
            "chunks": len(chunks),
            "vectors": vectors,
        }

    # ----------------------------------------------------------------------- ask

    def _guarded_client(self) -> GuardedClient:
        self._last_client = GuardedClient(self._client_factory(), self.breaker)
        return self._last_client

    def _ask(self, job: Row) -> Row:
        owner_id = job["owner_id"]
        asked = self.db.get_answer(owner_id, job["subject_id"])
        if asked is None:
            raise JobLost
        request = asked["request"]
        named: list[str] = request.get("document_ids") or []

        # Which documents: looked up AGAIN here, with the owner in the SQL. The web route
        # checked when the question came in, but that was then; a document can have been
        # deleted since, and the worker must not trust an id because it sits in a row.
        documents = self.db.documents_of(owner_id, named or None)
        if named:
            found = {d["document_id"]: d for d in documents}
            if len(found) < len(named):
                raise PermanentJobError("A document named in the question no longer exists.")
            broken = [d["title"] for d in documents if d["status"] in ("failed", "cancelled")]
            if broken:
                raise PermanentJobError(f"A named document was never ingested: {broken[0]!r}.")
            waiting = [d["title"] for d in documents if d["status"] != "done"]
            if waiting:
                raise RetryableJobError(f"Still being ingested: {waiting[0]!r}.")
        ready = [d for d in documents if d["status"] == "done" and d["engine_document_id"]]

        # Fail fast: if the model is taken for down, say so now and do not search first.
        try:
            self.breaker.check()
        except LLMError as refused:
            raise RetryableJobError(public_message(refused)) from refused

        self._beat(job, "answering")
        self._last_client = None
        with tracing.span(
            tracing.SPAN_ANSWER, **{"prooflayer.workflow": request.get("mode", "pipeline")}
        ):
            answer, seconds = self.engine.ask(
                asked["question"],
                workflow=Workflow(request.get("mode", "pipeline")),
                # Vectors exist only when the embedding model does. Keyword search always works.
                search_mode=SearchMode.hybrid
                if self.embedder() is not None
                else SearchMode.keyword,
                top_k=self.settings.ask_top_k,
                # BOTH limits, always: the owner's collection, and inside it exactly the engine
                # documents that the owner's records point to. So chunks left behind by a
                # half-finished delete are never read either.
                where=SearchFilter(
                    collection=collection_of(owner_id),
                    document_ids=[d["engine_document_id"] for d in ready],
                ),
                keep_partial=True,
                max_extra_rounds=2,
            )
        client = self._last_client
        failure = client.last_error if client is not None else None
        if (
            failure is not None
            and failure.kind in _NOT_AN_ANSWER
            and answer.abstained
            and answer.abstain_reason is AbstainReason.model_error
        ):
            # The engine reports every model failure as "no answer". For a stored answer that
            # is wrong when the model was never heard: unreachable, timed out, or refusing
            # the request (a wrong key). The question was not answered with "I cannot tell",
            # it was not answered. (A reply that was not the JSON asked for IS stored: the
            # model spoke, and asking again with the same input gives the same reply.)
            log.warning("job %s: model call failed: %s", job["job_id"], failure)
            raise RetryableJobError(public_message(failure))

        body = answer.model_dump(mode="json")
        # The engine knows its own document ids. The owner knows theirs. This map lets a
        # reader of the answer get from a quote to the document they uploaded.
        body["documents"] = {
            d["engine_document_id"]: {"document_id": d["document_id"], "title": d["title"]}
            for d in ready
        }
        body["seconds"] = round(seconds, 3)
        if self.engine.has_trace(answer.answer_id):
            body["trace"] = self.engine.get_trace(answer.answer_id).model_dump(mode="json")
        self._beat(job, "finishing")
        return {"body": body}
