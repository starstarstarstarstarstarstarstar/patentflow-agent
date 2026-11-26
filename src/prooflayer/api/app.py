"""The HTTP API of the engine: `create_app()` and every route.

There is NO sign-in here. This is the engine on its own, meant for one machine (it listens on
127.0.0.1 unless told otherwise). Users, roles and "whose document is this" belong to the web
service in `src/prooflayer_cloud/`, which is built on top.

How a request travels: the route below checks the input (FastAPI does most of it from the typed
models in `schemas.py`), calls `EngineService`, and returns a typed model. Anything that goes
wrong is raised as `ApiError` and turned into the one error body of `errors.py`.

A route written `def` (not `async def`) is run by FastAPI on a worker thread, so a slow parse
or a slow model call does not stop other requests from being answered.

This file does NOT start with `from __future__ import annotations`, unlike most of the engine.
That line turns every type hint into text that is looked up later among the names at the top
of the file. FastAPI reads the hints of each route to learn its parameters, and some of the
hints here (`Engine`, `AnswerId`) are names made INSIDE `create_app`, which such a lookup
cannot see.
"""

import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, Path, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import prooflayer
from prooflayer.agent import AgentTrace
from prooflayer.api import schemas as s
from prooflayer.api.errors import ApiError, error_responses, install_error_handlers, not_found
from prooflayer.api.service import ACCEPTED_CONTENT, EngineService, too_large
from prooflayer.api.settings import (
    ASK_MAX_TOP_K,
    PAGE_SIZE_DEFAULT,
    PAGE_SIZE_MAX,
    QUERY_MAX_CHARS,
    SEARCH_MAX_TOP_K,
    ApiSettings,
)
from prooflayer.interfaces import Embedder, Reranker
from prooflayer.models import Answer, Document, DocumentSummary, RetrievalQuery, SearchFilter

DESCRIPTION = """
The ProofLayer engine over HTTP: put documents in, search them, ask questions, and get answers
whose every statement carries the quote it rests on and the place of that quote in the source.

**Positions.** A place in a document is a page number and two character offsets into that
page's text (`char_start` included, `char_end` not, as in a Python slice).

**Errors.** Every response with a status of 400 or above has the same body:
`{"error": {"code", "message", "details", "request_id"}}`.

**An answer that abstains is not an error.** When the documents do not support an answer, or
the model fails, `POST /v1/ask` still returns 200 with `answer.abstained` set and the reason.

**No sign-in.** This API has no users and no access control. Do not expose it to a network.
"""

TAGS = [
    {"name": "documents", "description": "Put a document in, list them, read their pages."},
    {"name": "search", "description": "Find chunks by words, by meaning, or both."},
    {"name": "ask", "description": "Ask a question; read an answer with its evidence."},
    {"name": "health", "description": "Is the server up, and what is installed."},
]

_REQUEST_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
Limit = Annotated[int, Query(ge=1, le=PAGE_SIZE_MAX, description="Page size")]
Offset = Annotated[int, Query(ge=0, description="Items to skip")]
DocumentId = Annotated[str, Path(max_length=64, examples=["doc_3f2a9c0d1b7e4a55"])]
CollectionQuery = Annotated[
    str, Query(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", description="The collection")
]


class RequestIdMiddleware:
    """Gives every request an id, in `request.state.request_id` and the `X-Request-ID` header.

    A middleware wraps the whole application: it sees each request before the routes do and
    each response after. An id sent by the caller is kept when it is short and plain.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        sent = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = sent if _REQUEST_ID.fullmatch(sent) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        await self.app(scope, receive, send_with_id)


async def read_limited(request: Request, limit: int) -> bytes:
    """The request body, refused as soon as it is known to be larger than `limit`.

    Two checks, because the first can be wrong: the `Content-Length` header is what the sender
    SAYS the size is, and a sender can leave it out or lie. So the bytes are also counted as
    they arrive, and reading stops at the limit instead of filling the memory first.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large(limit)
    parts: list[bytes] = []
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > limit:
            raise too_large(limit)
        parts.append(part)
    return b"".join(parts)


def create_app(
    settings: ApiSettings | None = None,
    *,
    store: Any = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    client_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    """Build the application. With no arguments everything comes from the environment."""
    settings = settings or ApiSettings()
    service = EngineService(
        settings,
        store=store,
        embedder=embedder,
        reranker=reranker,
        client_factory=client_factory,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        service.close()  # runs when the server shuts down

    app = FastAPI(
        title="ProofLayer engine API",
        version=prooflayer.__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.service = service
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)

    def engine() -> EngineService:
        return service

    Engine = Annotated[EngineService, Depends(engine)]  # noqa: N806  (reads as a type below)

    def document_or_404(document_id: str) -> Document:
        document = service.store.get_document(document_id)
        if document is None:
            raise not_found("document", document_id)
        return document

    def ingest_response(status: s.IngestStatus, response: Response) -> s.IngestStatus:
        # 201 "created" when the work is finished, 202 "accepted" when it is still to be done.
        if status.status is s.IngestStage.failed:
            raise ApiError(422, "ingest_failed", f"The file could not be ingested: {status.error}")
        response.status_code = 201 if status.status is s.IngestStage.done else 202
        response.headers["Location"] = f"/v1/ingests/{status.ingest_id}"
        return status

    # ------------------------------------------------------------------------- health

    @app.get("/health", tags=["health"], summary="Is the server up", response_model=s.Health)
    def health(svc: Engine) -> s.Health:
        """Reads the store and looks for the model files. It loads no model and does NOT call
        the model server, so `llm` only repeats the settings."""
        status, name, detail = svc.embedder_health()
        base_url, model = svc.llm_settings()
        return s.Health(
            status="ok",
            version=prooflayer.__version__,
            store=s.StoreHealth(backend=svc.backend, counts=svc.store.counts()),
            embedder=s.ModelHealth(status=status, name=name, detail=detail),
            reranker=svc.reranker_line(),
            llm=s.LlmHealth(base_url=base_url, model=model),
            ingests_running=svc.ingests_running(),
            register_enabled=settings.register_root is not None,
            limits=s.Limits(
                max_upload_bytes=settings.max_upload_bytes,
                query_max_chars=QUERY_MAX_CHARS,
                search_max_top_k=SEARCH_MAX_TOP_K,
                ask_max_top_k=ASK_MAX_TOP_K,
                page_size_max=PAGE_SIZE_MAX,
                accepted_content=ACCEPTED_CONTENT,
            ),
        )

    # ---------------------------------------------------------------------- documents

    binary = {"schema": {"type": "string", "format": "binary"}}

    @app.post(
        "/v1/documents",
        tags=["documents"],
        summary="Upload a document",
        response_model=s.IngestStatus,
        status_code=202,
        responses={
            201: {"model": s.IngestStatus, "description": "Ingested (`wait=true`)"},
            **error_responses(400, 413, 415, 422),
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "description": "The bytes of the file, as they are (not a form).",
                "content": {
                    kind: binary for kind in [*ACCEPTED_CONTENT, "application/octet-stream"]
                },
            }
        },
    )
    async def upload_document(
        request: Request,
        response: Response,
        background: BackgroundTasks,
        svc: Engine,
        filename: Annotated[
            str | None,
            Query(max_length=300, description="A name to show; not used to decide the type"),
        ] = None,
        collection: CollectionQuery = "default",
        title: Annotated[str | None, Query(max_length=300)] = None,
        wait: Annotated[
            bool, Query(description="Answer only when the ingest has finished")
        ] = False,
    ) -> s.IngestStatus:
        """Send the file as the body of the request: `curl --data-binary @paper.pdf`.

        The kind of file is decided from its first bytes (PDF, XML, or UTF-8 text); the
        `Content-Type` header and the file name are not trusted. Sending the same bytes to the
        same collection again gives the same `document_id` and replaces the document.

        Without `wait` the answer comes at once with status 202 and the work goes on in the
        background: poll `GET /v1/ingests/{ingest_id}` until `status` is `done` or `failed`.
        """
        data = await read_limited(request, settings.max_upload_bytes)
        status = svc.start_ingest(data, source_name=filename, collection=collection)
        if wait:
            # The work is heavy and not async, so it goes to a worker thread; the server
            # keeps answering other requests meanwhile.
            status = await run_in_threadpool(svc.run_ingest, status.ingest_id, data, title)
        else:
            background.add_task(svc.run_ingest, status.ingest_id, data, title)
        return ingest_response(status, response)

    @app.post(
        "/v1/documents/register",
        tags=["documents"],
        summary="Register a file that is already on the server",
        response_model=s.IngestStatus,
        status_code=202,
        responses={
            201: {"model": s.IngestStatus, "description": "Ingested (`wait` true)"},
            **error_responses(400, 403, 404, 413, 415, 422),
        },
    )
    def register_document(
        body: s.RegisterRequest, response: Response, background: BackgroundTasks, svc: Engine
    ) -> s.IngestStatus:
        """Ingest a file by its path below the server's register folder
        (`PROOFLAYER_API_REGISTER_ROOT`). Switched off (403) while that folder is not set. The
        same size and type checks as an upload apply."""
        data, name = svc.read_registered(body.path)
        status = svc.start_ingest(data, source_name=name, collection=body.collection)
        if body.wait:
            status = svc.run_ingest(status.ingest_id, data, body.title)
        else:
            background.add_task(svc.run_ingest, status.ingest_id, data, body.title)
        return ingest_response(status, response)

    @app.get(
        "/v1/ingests",
        tags=["documents"],
        summary="List ingests, newest first",
        response_model=s.Paginated[s.IngestStatus],
    )
    def list_ingests(
        svc: Engine, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> s.Paginated[s.IngestStatus]:
        """Ingest records are kept in memory: they are gone after a restart of the server. The
        documents themselves are in the database and stay."""
        found = svc.list_ingests()
        return s.Paginated[s.IngestStatus](
            items=found[offset : offset + limit], total=len(found), limit=limit, offset=offset
        )

    @app.get(
        "/v1/ingests/{ingest_id}",
        tags=["documents"],
        summary="Status of one ingest",
        response_model=s.IngestStatus,
        responses=error_responses(404),
    )
    def get_ingest(ingest_id: Annotated[str, Path(max_length=64)], svc: Engine) -> s.IngestStatus:
        return svc.get_ingest(ingest_id)

    @app.get(
        "/v1/documents",
        tags=["documents"],
        summary="List documents",
        response_model=s.Paginated[DocumentSummary],
    )
    def list_documents(
        svc: Engine,
        collection: Annotated[str | None, Query(max_length=64)] = None,
        limit: Limit = PAGE_SIZE_DEFAULT,
        offset: Offset = 0,
    ) -> s.Paginated[DocumentSummary]:
        found = svc.store.list_documents(collection=collection)
        return s.Paginated[DocumentSummary](
            items=found[offset : offset + limit], total=len(found), limit=limit, offset=offset
        )

    @app.get(
        "/v1/documents/{document_id}",
        tags=["documents"],
        summary="One document: facts and a line per page",
        response_model=s.DocumentDetail,
        responses=error_responses(404),
    )
    def get_document(document_id: DocumentId, svc: Engine) -> s.DocumentDetail:
        document = document_or_404(document_id)
        return s.DocumentDetail(
            document=document.summary(),
            parser=document.parser,
            metadata=document.metadata,
            chunk_count=len(svc.store.chunks_of(document_id)),
            pages=[
                s.PageInfo(
                    page_number=p.page_number,
                    chars=len(p.text),
                    blocks=len(p.blocks),
                    tables=len(p.tables),
                    width=p.width,
                    height=p.height,
                )
                for p in document.pages
            ],
        )

    @app.get(
        "/v1/documents/{document_id}/pages/{page_number}",
        tags=["documents"],
        summary="The blocks and tables of one page",
        response_model=s.PageBlocks,
        responses=error_responses(404),
    )
    def get_page(
        document_id: DocumentId,
        page_number: Annotated[int, Path(ge=1, description="Pages count from 1")],
        limit: Limit = PAGE_SIZE_DEFAULT,
        offset: Offset = 0,
        include_text: Annotated[
            bool, Query(description="Also return the page's whole text")
        ] = False,
    ) -> s.PageBlocks:
        document = document_or_404(document_id)
        page = next((p for p in document.pages if p.page_number == page_number), None)
        if page is None:
            raise ApiError(
                404,
                "page_not_found",
                f"Document {document_id!r} has {len(document.pages)} page(s); "
                f"there is no page {page_number}.",
            )
        return s.PageBlocks(
            document_id=document_id,
            page_number=page.page_number,
            width=page.width,
            height=page.height,
            chars=len(page.text),
            total=len(page.blocks),
            limit=limit,
            offset=offset,
            items=page.blocks[offset : offset + limit],
            tables=page.tables,
            text=page.text if include_text else None,
        )

    # ------------------------------------------------------------------------- search

    @app.post(
        "/v1/search",
        tags=["search"],
        summary="Search the chunks",
        response_model=s.SearchResponse,
        responses=error_responses(422, 503),
    )
    def search(body: s.SearchRequest, svc: Engine) -> s.SearchResponse:
        """It is a POST because the query and its filters travel in a JSON body; nothing is
        changed on the server. Page through the hits with `offset`."""
        retriever = svc.retriever(body.mode, rerank=body.rerank)
        # One more than needed is asked for: if it comes back, there is a next page.
        wanted = body.offset + body.top_k + 1
        hits = retriever.retrieve(
            RetrievalQuery(
                text=body.query,
                top_k=wanted,
                where=SearchFilter(collection=body.collection, document_ids=body.document_ids),
            )
        )
        page = hits[body.offset : body.offset + body.top_k]
        return s.SearchResponse(
            query=body.query,
            mode=body.mode,
            retriever=retriever.name,
            reranked=body.rerank,
            limit=body.top_k,
            offset=body.offset,
            has_more=len(hits) > body.offset + body.top_k,
            items=[
                s.SearchHit(
                    rank=hit.rank,
                    score=hit.score,
                    retriever=hit.retriever,
                    component_scores=hit.component_scores,
                    chunk_id=hit.chunk.chunk_id,
                    document_id=hit.chunk.document_id,
                    ordinal=hit.chunk.ordinal,
                    kind=hit.chunk.kind,
                    heading_path=hit.chunk.heading_path,
                    text=hit.chunk.text,
                    spans=hit.chunk.spans,
                )
                for hit in page
            ],
        )

    # ---------------------------------------------------------------------------- ask

    def envelope(answer: Answer, svc: EngineService, include_retrieved: bool) -> dict[str, Any]:
        if not include_retrieved:
            # The passages shown to the model are long. They stay in the database; they are
            # left out of the response unless asked for.
            answer = answer.model_copy(update={"retrieved": []})
        return {"answer": answer, "trace_available": svc.has_trace(answer.answer_id)}

    @app.post(
        "/v1/ask",
        tags=["ask"],
        summary="Ask a question",
        response_model=s.AskResponse,
        responses=error_responses(422, 503),
    )
    def ask(body: s.AskRequest, svc: Engine) -> s.AskResponse:
        """Retrieves passages, has the model draft statements with quotes, and checks each
        quote against the source. The request waits for all of that: seconds with the
        pipeline, up to minutes with the agent on a local model.

        The answer is saved and can be read again with `GET /v1/answers/{answer_id}`. The same
        question over the same passages gives the same `answer_id` and replaces the saved one.
        """
        if not body.question.strip():
            raise ApiError(422, "validation_error", "The question is only spaces.")
        answer, elapsed = svc.ask(
            body.question,
            workflow=body.workflow,
            search_mode=body.search_mode,
            top_k=body.top_k,
            where=SearchFilter(collection=body.collection, document_ids=body.document_ids),
            keep_partial=body.keep_partial,
            max_extra_rounds=body.max_extra_rounds,
        )
        return s.AskResponse(
            **envelope(answer, svc, body.include_retrieved),
            workflow=body.workflow,
            elapsed_s=round(elapsed, 3),
        )

    AnswerId = Annotated[str, Path(max_length=64, examples=["ans_3f2a9c0d1b7e4a55"])]  # noqa: N806

    @app.get(
        "/v1/answers/{answer_id}",
        tags=["ask"],
        summary="A saved answer with its claims and evidence",
        response_model=s.AnswerEnvelope,
        responses=error_responses(404),
    )
    def get_answer(
        answer_id: AnswerId,
        svc: Engine,
        include_retrieved: Annotated[
            bool, Query(description="Also return every passage that was shown to the model")
        ] = False,
    ) -> s.AnswerEnvelope:
        answer = svc.store.get_answer(answer_id)
        if answer is None:
            raise not_found("answer", answer_id)
        return s.AnswerEnvelope(**envelope(answer, svc, include_retrieved))

    @app.get(
        "/v1/answers/{answer_id}/trace",
        tags=["ask"],
        summary="The agent's record of how it got to an answer",
        response_model=AgentTrace,
        responses=error_responses(404),
    )
    def get_trace(answer_id: AnswerId, svc: Engine) -> AgentTrace:
        """Only an answer made with `workflow: agent` has a trace: every step the agent took,
        each query, and what each round found. Traces are files in the server's data folder."""
        return svc.get_trace(answer_id)

    # FastAPI writes into the OpenAPI page that a validation error (422) has FastAPI's own body
    # shape. This server answers a validation error with the SAME body as every other error
    # (`install_error_handlers`), so the page is corrected to say what is really sent.
    build_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        spec = build_openapi()  # FastAPI builds it once and then hands back the same dict
        for methods in spec["paths"].values():
            for operation in methods.values():
                answer_422 = operation.get("responses", {}).get("422")
                if answer_422 is not None:
                    answer_422["description"] = "A field failed validation"
                    answer_422["content"] = {
                        "application/json": {"schema": {"$ref": "#/components/schemas/ErrorBody"}}
                    }
        for unused in ("HTTPValidationError", "ValidationError"):
            spec["components"]["schemas"].pop(unused, None)
        return spec

    app.openapi = openapi  # type: ignore[method-assign]
    return app
