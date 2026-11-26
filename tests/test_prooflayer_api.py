"""The engine's HTTP API, called through FastAPI's test client.

No test here needs a model, a key or a network: the store is a SQLite file in a temporary
folder, the embedder is the 32-slot stand-in from `prooflayer_fakes`, and the "model" is the
scripted client of the pipeline tests (it returns the replies it was given, in order).

FastAPI's `TestClient` calls the application in-process. It also runs a route's background
tasks before the call returns, which is why a test can upload without `wait` and read the
finished status on the next line.
"""

from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient
from prooflayer_fakes import HashEmbedder, ShortestFirstReranker
from test_prooflayer_pipeline import ScriptedClient, claim, drafted

from prooflayer.api import ApiSettings, create_app, detect_media_type
from prooflayer.api import service as service_module
from prooflayer.api.errors import ApiError
from prooflayer.generate import LLMError
from prooflayer.retrieve import ModelNotInstalled
from prooflayer.store import SqliteStore

FURNACE = (
    b"The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours "
    b"in air.\n\nThe catalyst contained 5 wt% nickel on alumina.\n\n"
    b"No lead was added to the catalyst."
)
QUESTION = "At what temperature were the pellets calcined?"
CALCINED = claim(
    "The pellets were calcined at 800 C for 4 hours.", "calcined at 800 C for 4 hours in air"
)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def pdf_bytes(text: str) -> bytes:
    """A real one-page PDF with a line of text on it."""
    made = pymupdf.open()
    made.new_page().insert_text((72, 100), text)
    return made.tobytes()


class Api:
    """The test client plus the things a test wants to look at afterwards."""

    def __init__(self, tmp_path, **settings):
        self.settings = ApiSettings(data_dir=tmp_path / "data", **settings)
        self.store = SqliteStore(tmp_path / "store.sqlite3", dimension=HashEmbedder.dimension)
        self.replies: list = []  # what the scripted model will say, in order
        self.models: list[ScriptedClient] = []  # one per question that reached the model
        self.app = create_app(
            self.settings,
            store=self.store,
            embedder=HashEmbedder(),
            reranker=ShortestFirstReranker(),
            client_factory=self._model,
        )
        self.http = TestClient(self.app, raise_server_exceptions=False)

    def _model(self) -> ScriptedClient:
        model = ScriptedClient(*self.replies)
        self.replies = []
        self.models.append(model)
        return model

    def upload(self, data: bytes = FURNACE, **params):
        params.setdefault("wait", "true")
        return self.http.post("/v1/documents", content=data, params=params)


@pytest.fixture
def api(tmp_path):
    made = Api(tmp_path)
    yield made
    made.store.close()


def error_of(response, status: int) -> dict:
    """The error of a response, after checking it has the one agreed shape."""
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details", "request_id"}
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]
    return body["error"]


# ---------------------------------------------------------------------------------- health


def test_health_says_what_is_there_without_calling_a_model(api):
    response = api.http.get("/health", headers={"X-Request-ID": "my-id-1"})
    body = response.json()

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "my-id-1"  # a plain id from the caller is kept
    assert body["status"] == "ok"
    assert body["store"]["backend"] == "sqlite"
    assert body["store"]["counts"]["documents"] == 0
    assert body["embedder"] == {"status": "loaded", "name": "fake-hash/1", "detail": ""}
    assert body["llm"]["contacted"] is False
    assert body["limits"]["max_upload_bytes"] == api.settings.max_upload_bytes
    assert api.models == []


def test_a_request_id_that_is_not_plain_is_replaced(api):
    response = api.http.get("/health", headers={"X-Request-ID": "x" * 200})
    assert len(response.headers["X-Request-ID"]) == 32


# ---------------------------------------------------------------------------------- upload


def test_upload_and_wait_gives_a_finished_ingest(api):
    response = api.upload(filename="furnace.txt", title="Furnace notes")
    status = response.json()

    assert response.status_code == 201
    assert response.headers["Location"] == f"/v1/ingests/{status['ingest_id']}"
    assert status["status"] == "done"
    assert status["media_type"] == "text/plain"
    assert status["size_bytes"] == len(FURNACE)
    assert (status["pages"], status["warnings"], status["error"]) == (1, [], None)
    assert status["chunks"] >= 1
    assert status["vectors"] == status["chunks"]
    counts = api.store.counts()
    assert (counts["documents"], counts["vectors"]) == (1, status["chunks"])
    assert api.http.get(f"/v1/documents/{status['document_id']}").json()["document"]["title"] == (
        "Furnace notes"
    )


def test_upload_without_wait_is_accepted_and_the_status_can_be_polled(api):
    response = api.upload(wait="false")
    accepted = response.json()

    assert response.status_code == 202
    assert accepted["status"] == "queued"
    assert accepted["pages"] is None
    # The document id is known before any parsing: it is made from the bytes.
    polled = api.http.get(f"/v1/ingests/{accepted['ingest_id']}").json()
    assert polled["status"] == "done"
    assert polled["document_id"] == accepted["document_id"]
    assert polled["finished_at"] is not None
    listed = api.http.get("/v1/ingests").json()
    assert (listed["total"], listed["items"][0]["ingest_id"]) == (1, accepted["ingest_id"])


def test_the_same_bytes_twice_are_one_document(api):
    first, second = api.upload().json(), api.upload().json()

    assert first["document_id"] == second["document_id"]
    assert first["ingest_id"] != second["ingest_id"]
    assert api.http.get("/v1/documents").json()["total"] == 1
    # The same bytes in another collection are another document.
    other = api.upload(collection="other").json()
    assert other["document_id"] != first["document_id"]
    assert api.http.get("/v1/documents").json()["total"] == 2
    assert api.http.get("/v1/documents", params={"collection": "other"}).json()["total"] == 1


def test_the_type_comes_from_the_bytes_and_never_from_the_name(api):
    # An image that calls itself a PDF, in the name and in the header: refused.
    lying = api.http.post(
        "/v1/documents",
        content=PNG,
        params={"filename": "paper.pdf", "wait": "true"},
        headers={"Content-Type": "application/pdf"},
    )
    assert error_of(lying, 415)["code"] == "unsupported_media_type"
    assert "PNG" in lying.json()["error"]["message"]

    # A PDF that calls itself an image: read as the PDF it is.
    honest = api.http.post(
        "/v1/documents",
        content=pdf_bytes("The melt was held at 1450 C."),
        params={"filename": "photo.png", "wait": "true"},
        headers={"Content-Type": "image/png"},
    )
    assert honest.status_code == 201, honest.text
    assert honest.json()["media_type"] == "application/pdf"
    detail = api.http.get(f"/v1/documents/{honest.json()['document_id']}").json()
    assert detail["parser"].startswith("pymupdf")
    assert detail["document"]["source_name"] == "photo.png"  # kept as a label only


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"%PDF-1.7 rest", "application/pdf"),
        (b"\xef\xbb\xbf  <?xml version='1.0'?><a/>", "application/xml"),
        ("Temperature 5 °C".encode(), "text/plain"),
    ],
)
def test_detect_media_type_accepts(data, expected):
    assert detect_media_type(data) == expected


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"", 400, "empty_file"),
        (b"  \n\t ", 400, "empty_file"),
        (PNG, 415, "unsupported_media_type"),
        (b"PK\x03\x04 a docx is a zip", 415, "unsupported_media_type"),
        (b"plain start then a zero byte \x00 here", 415, "unsupported_media_type"),
        ("café".encode("latin-1"), 415, "unsupported_media_type"),  # text, but not UTF-8
    ],
)
def test_detect_media_type_refuses(data, status, code):
    with pytest.raises(ApiError) as caught:
        detect_media_type(data)
    assert (caught.value.status, caught.value.code) == (status, code)


def test_a_file_over_the_limit_is_refused_with_and_without_a_length_header(tmp_path):
    api = Api(tmp_path, max_upload_bytes=200)
    try:
        assert api.upload(b"a" * 200).status_code == 201
        assert error_of(api.upload(b"a" * 201), 413)["code"] == "file_too_large"
        # Sent in pieces, the request has no Content-Length header at all. The bytes are
        # counted as they arrive, so it is refused all the same.
        in_pieces = api.http.post(
            "/v1/documents", content=iter([b"a" * 150, b"a" * 150]), params={"wait": "true"}
        )
        assert error_of(in_pieces, 413)["code"] == "file_too_large"
        assert api.store.counts()["documents"] == 1
    finally:
        api.store.close()


def test_a_file_that_cannot_be_parsed_fails_loudly_or_in_the_status(api):
    broken = b"%PDF-1.7\nthis is not really a PDF"

    waited = api.upload(broken)
    assert error_of(waited, 422)["code"] == "ingest_failed"

    queued = api.upload(broken, wait="false")
    assert queued.status_code == 202
    status = api.http.get(f"/v1/ingests/{queued.json()['ingest_id']}").json()
    assert status["status"] == "failed"
    assert status["error"]
    assert api.store.counts()["documents"] == 0


def test_without_the_embedding_model_a_document_is_still_ingested(tmp_path, monkeypatch):
    def missing(*_args, **_kwargs):
        raise ModelNotInstalled("no model files in the cache")

    monkeypatch.setattr(service_module, "OnnxEmbedder", missing)
    settings = ApiSettings(data_dir=tmp_path / "data")
    store = SqliteStore(tmp_path / "store.sqlite3", dimension=HashEmbedder.dimension)
    http = TestClient(create_app(settings, store=store))
    try:
        status = http.post("/v1/documents", content=FURNACE, params={"wait": "true"}).json()
        assert (status["status"], status["vectors"]) == ("done", 0)
        assert "no vectors were made" in status["warnings"][0]

        by_words = http.post("/v1/search", json={"query": "nickel", "mode": "keyword"})
        assert by_words.json()["items"]
        by_meaning = http.post("/v1/search", json={"query": "nickel", "mode": "vector"})
        assert error_of(by_meaning, 503)["code"] == "embedder_unavailable"
    finally:
        store.close()


# -------------------------------------------------------------------------------- register


def test_register_is_off_until_a_folder_is_set(api):
    response = api.http.post("/v1/documents/register", json={"path": "a.txt"})
    assert error_of(response, 403)["code"] == "register_disabled"


def test_register_reads_only_below_its_folder(tmp_path):
    root = tmp_path / "inbox"
    root.mkdir()
    (root / "furnace.txt").write_bytes(FURNACE)
    (tmp_path / "secret.txt").write_text("outside the folder")
    api = Api(tmp_path, register_root=root)
    try:
        inside = api.http.post("/v1/documents/register", json={"path": "furnace.txt", "wait": True})
        assert inside.status_code == 201, inside.text
        assert inside.json()["source_name"] == "furnace.txt"

        for path in ("../secret.txt", str(tmp_path / "secret.txt")):
            outside = api.http.post("/v1/documents/register", json={"path": path})
            assert error_of(outside, 400)["code"] == "path_outside_root"
        missing = api.http.post("/v1/documents/register", json={"path": "nothing.txt"})
        assert error_of(missing, 404)["code"] == "file_not_found"
    finally:
        api.store.close()


# ------------------------------------------------------------------------------- documents


def test_documents_are_listed_a_page_at_a_time(api):
    for number in range(3):
        api.upload(f"Document number {number} is about kilns.".encode())

    first = api.http.get("/v1/documents", params={"limit": 2}).json()
    second = api.http.get("/v1/documents", params={"limit": 2, "offset": 2}).json()

    assert (first["total"], first["limit"], first["offset"], len(first["items"])) == (3, 2, 0, 2)
    assert len(second["items"]) == 1
    ids = [d["document_id"] for d in first["items"] + second["items"]]
    assert len(set(ids)) == 3  # no document on two pages, none left out
    for bad in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert error_of(api.http.get("/v1/documents", params=bad), 422)["code"] == (
            "validation_error"
        )


def test_a_document_and_its_page_blocks(api):
    document_id = api.upload(filename="furnace.txt").json()["document_id"]

    detail = api.http.get(f"/v1/documents/{document_id}").json()
    assert detail["document"]["page_count"] == 1
    assert detail["chunk_count"] >= 1
    assert detail["pages"][0]["blocks"] == 3

    page = api.http.get(
        f"/v1/documents/{document_id}/pages/1", params={"include_text": "true"}
    ).json()
    assert (page["total"], len(page["items"])) == (3, 3)
    for block in page["items"]:
        # THE rule of the engine, seen through the API: a block's offsets cut its own text
        # out of the page's text.
        assert page["text"][block["char_start"] : block["char_end"]] == block["text"]

    paged = api.http.get(
        f"/v1/documents/{document_id}/pages/1", params={"limit": 1, "offset": 2}
    ).json()
    assert [b["text"] for b in paged["items"]] == ["No lead was added to the catalyst."]
    assert paged["text"] is None


def test_what_is_not_there_is_a_404_with_the_same_body(api):
    document_id = api.upload().json()["document_id"]

    cases = {
        "/v1/documents/doc_nothing": "document_not_found",
        f"/v1/documents/{document_id}/pages/7": "page_not_found",
        "/v1/documents/doc_nothing/pages/1": "document_not_found",
        "/v1/ingests/ing_nothing": "ingest_not_found",
        "/v1/answers/ans_nothing": "answer_not_found",
        "/v1/answers/ans_nothing/trace": "trace_not_found",
        "/v1/no/such/route": "not_found",
    }
    for path, code in cases.items():
        assert error_of(api.http.get(path), 404)["code"] == code, path
    assert error_of(api.http.delete("/v1/search"), 405)["code"] == "method_not_allowed"
    assert error_of(api.http.get(f"/v1/documents/{document_id}/pages/0"), 422)["code"] == (
        "validation_error"
    )


# ---------------------------------------------------------------------------------- search


def test_search_by_words_by_meaning_and_both(api):
    document_id = api.upload().json()["document_id"]

    for mode, retriever in (("keyword", "keyword"), ("vector", "vector"), ("hybrid", "hybrid")):
        body = api.http.post("/v1/search", json={"query": "nickel alumina", "mode": mode}).json()
        assert body["retriever"] == retriever, body
        assert body["items"], mode
        top = body["items"][0]
        assert (top["rank"], top["document_id"]) == (1, document_id)
        assert "nickel" in top["text"]
        assert top["spans"][0]["page_number"] == 1
    assert body["items"][0]["component_scores"]  # hybrid shows what each retriever gave


def test_search_pages_through_the_hits(api):
    for number in range(5):
        api.upload(f"Kiln report {number}: the kiln reached {900 + number} C.".encode())

    def page(offset):
        return api.http.post(
            "/v1/search", json={"query": "kiln", "mode": "keyword", "top_k": 2, "offset": offset}
        ).json()

    pages = [page(0), page(2), page(4)]
    assert [len(p["items"]) for p in pages] == [2, 2, 1]
    assert [p["has_more"] for p in pages] == [True, True, False]
    ranks = [hit["rank"] for p in pages for hit in p["items"]]
    assert ranks == [1, 2, 3, 4, 5]  # the rank is the place in the whole search
    assert len({hit["chunk_id"] for p in pages for hit in p["items"]}) == 5


def test_search_filters_and_rerank(api):
    here = api.upload().json()["document_id"]
    api.upload(b"The kiln holds nickel ore.", collection="other")

    only = api.http.post(
        "/v1/search", json={"query": "nickel", "mode": "keyword", "collection": "default"}
    ).json()
    assert {hit["document_id"] for hit in only["items"]} == {here}
    none = api.http.post(
        "/v1/search", json={"query": "nickel", "mode": "keyword", "document_ids": ["doc_x"]}
    ).json()
    assert (none["items"], none["has_more"]) == ([], False)

    reranked = api.http.post(
        "/v1/search", json={"query": "nickel", "mode": "keyword", "rerank": True}
    ).json()
    assert (reranked["reranked"], reranked["retriever"]) == (True, "keyword+rerank")
    assert reranked["items"]


def test_rerank_without_the_model_is_a_503_that_says_what_to_do(tmp_path, monkeypatch):
    def missing(*_args, **_kwargs):
        raise ModelNotInstalled("no reranker files in the cache")

    monkeypatch.setattr(service_module, "OnnxCrossEncoderReranker", missing)
    store = SqliteStore(tmp_path / "store.sqlite3", dimension=HashEmbedder.dimension)
    app = create_app(ApiSettings(data_dir=tmp_path), store=store, embedder=HashEmbedder())
    try:
        response = TestClient(app).post("/v1/search", json={"query": "nickel", "rerank": True})
        error = error_of(response, 503)
        assert error["code"] == "reranker_unavailable"
        assert "rerank set to false" in error["message"]
    finally:
        store.close()


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"query": "x" * 1001}, "body.query"),
        ({"query": ""}, "body.query"),
        ({"query": "kiln", "top_k": 51}, "body.top_k"),
        ({"query": "kiln", "mode": "telepathy"}, "body.mode"),
        ({"query": "kiln", "collection": "../etc"}, "body.collection"),
        ({"query": "kiln", "topk": 3}, "body.topk"),  # a misspelt field is an error, not ignored
        ({}, "body.query"),
    ],
)
def test_search_input_limits(api, body, field):
    error = error_of(api.http.post("/v1/search", json=body), 422)
    assert error["code"] == "validation_error"
    assert [d["field"] for d in error["details"]] == [field]
    # What was sent is not echoed back in the error.
    assert "x" * 50 not in str(error)


# ------------------------------------------------------------------------------------- ask


def test_ask_returns_claims_with_evidence_that_points_into_the_page(api):
    document_id = api.upload().json()["document_id"]
    api.replies = [drafted(CALCINED)]

    response = api.http.post("/v1/ask", json={"question": QUESTION, "search_mode": "keyword"})
    body = response.json()
    answer = body["answer"]

    assert response.status_code == 200, response.text
    assert (body["workflow"], body["trace_available"]) == ("pipeline", False)
    assert (answer["abstained"], answer["support"]) == (False, "supported")
    assert answer["retrieved"] == []  # left out unless asked for
    (kept,) = answer["claims"]
    assert kept["support"] == "supported"
    assert kept["verifier"].startswith("rules/")
    (evidence,) = kept["evidence"]
    (span,) = evidence["spans"]
    page = api.http.get(
        f"/v1/documents/{document_id}/pages/{span['page_number']}",
        params={"include_text": "true"},
    ).json()
    # The quote is exactly what stands at the span the answer names.
    assert page["text"][span["char_start"] : span["char_end"]] == evidence["quote"]
    assert answer["usage"]["model_calls"] == 1

    # The answer was saved and reads back the same.
    saved = api.http.get(f"/v1/answers/{answer['answer_id']}").json()
    assert saved["answer"]["claims"] == answer["claims"]
    full = api.http.get(
        f"/v1/answers/{answer['answer_id']}", params={"include_retrieved": "true"}
    ).json()
    assert full["answer"]["retrieved"][0]["chunk"]["document_id"] == document_id


def test_a_made_up_quote_is_dropped_and_shown_as_dropped(api):
    api.upload()
    api.replies = [drafted(CALCINED, claim("Lead was added.", "lead oxide was added at 3 wt%"))]

    answer = api.http.post("/v1/ask", json={"question": QUESTION, "search_mode": "keyword"}).json()[
        "answer"
    ]

    assert [c["statement"] for c in answer["claims"]] == [CALCINED["statement"]]
    (dropped,) = answer["dropped"]
    # The engine calls a quote it cannot find `unsupported`. (`invalid_citation` is kept for
    # evidence that names a passage that was never shown.)
    assert dropped["support"] == "unsupported"
    assert dropped["evidence"][0]["spans"] == []  # the quote was found nowhere


def test_ask_with_nothing_to_read_abstains_without_calling_the_model(api):
    response = api.http.post("/v1/ask", json={"question": QUESTION})
    answer = response.json()["answer"]

    assert response.status_code == 200  # an abstention is an answer, not an HTTP error
    assert (answer["abstained"], answer["abstain_reason"]) == (True, "no_evidence")
    assert api.models[0].prompts == []


def test_a_model_failure_is_an_abstention_with_the_reason(api):
    api.upload()
    api.replies = [LLMError("the model server did not answer", kind="transport")]

    answer = api.http.post("/v1/ask", json={"question": QUESTION, "search_mode": "keyword"}).json()[
        "answer"
    ]

    assert (answer["abstained"], answer["abstain_reason"]) == (True, "model_error")
    assert "did not answer" in answer["abstain_detail"]


def test_ask_with_the_agent_keeps_a_trace(api):
    api.upload()
    api.replies = [{"queries": []}, drafted(CALCINED)]  # the plan, then the draft

    body = api.http.post(
        "/v1/ask", json={"question": QUESTION, "workflow": "agent", "search_mode": "keyword"}
    ).json()

    assert (body["workflow"], body["trace_available"]) == ("agent", True)
    assert body["answer"]["claims"][0]["support"] == "supported"
    answer_id = body["answer"]["answer_id"]
    trace = api.http.get(f"/v1/answers/{answer_id}/trace").json()
    assert trace["answer_id"] == answer_id
    assert [t["node"] for t in trace["transitions"]] == [
        "plan",
        "retrieve",
        "extract",
        "verify",
        "decide",
        "draft",
    ]
    assert api.http.get(f"/v1/answers/{answer_id}").json()["trace_available"] is True


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"question": "q" * 1001}, "body.question"),
        ({"question": "why", "top_k": 25}, "body.top_k"),
        ({"question": "why", "workflow": "committee"}, "body.workflow"),
        ({"question": "why", "max_extra_rounds": 3}, "body.max_extra_rounds"),
    ],
)
def test_ask_input_limits(api, body, field):
    error = error_of(api.http.post("/v1/ask", json=body), 422)
    assert [d["field"] for d in error["details"]] == [field]
    assert api.models == []  # refused before any model was made


def test_a_question_of_spaces_is_refused(api):
    assert error_of(api.http.post("/v1/ask", json={"question": "   "}), 422)["code"] == (
        "validation_error"
    )


def test_a_trace_id_can_never_name_a_file_outside_the_trace_folder(api):
    api.settings.trace_dir.mkdir(parents=True)
    (api.settings.data_dir / "secret.json").write_text("{}")
    assert api.app.state.service._trace_path("../secret") is None
    assert api.app.state.service._trace_path("ans_0123456789abcdef") is not None


# ----------------------------------------------------------------------------- the surface


def test_a_bug_gives_a_500_that_shows_no_internals(api, monkeypatch):
    def boom(_document_id):
        raise RuntimeError("SELECT secret FROM /home/somebody/store.sqlite3")

    monkeypatch.setattr(api.store, "get_document", boom)
    response = api.http.get("/v1/documents/doc_1")

    error = error_of_500(response)
    assert error["code"] == "internal_error"
    assert "SELECT" not in response.text and "somebody" not in response.text


def error_of_500(response) -> dict:
    # The outermost error handler sits outside the middleware that sets the header, so a 500
    # carries the request id in its body only.
    assert response.status_code == 500
    body = response.json()
    assert set(body["error"]) == {"code", "message", "details", "request_id"}
    assert len(body["error"]["request_id"]) == 32
    return body["error"]


def test_the_openapi_page_describes_every_route(api):
    spec = api.http.get("/openapi.json").json()
    operations = [
        (path, method, operation)
        for path, methods in spec["paths"].items()
        for method, operation in methods.items()
    ]

    assert len(operations) == 12
    for path, method, operation in operations:
        where = f"{method.upper()} {path}"
        assert operation.get("summary"), where
        assert operation.get("tags"), where
        success = [code for code in operation["responses"] if code.startswith("2")]
        for code in success:
            assert "$ref" in str(operation["responses"][code]["content"]), where  # a typed body
        errors = [code for code in operation["responses"] if code[0] in "45"]
        if path != "/health":
            assert errors, where
        for code in errors:
            # Every error a route can return is documented with the ONE error body. Seen to
            # fail first: FastAPI documents a 422 with its own shape unless told otherwise.
            assert "ErrorBody" in str(operation["responses"][code]), f"{where} {code}"
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    upload = spec["paths"]["/v1/documents"]["post"]["requestBody"]["content"]
    assert set(upload) == {
        "application/pdf",
        "application/xml",
        "text/plain",
        "application/octet-stream",
    }
    assert api.http.get("/docs").status_code == 200


def test_the_api_on_both_back_ends(prooflayer_store, tmp_path):
    """The same few calls on SQLite and on PostgreSQL (skipped when PostgreSQL is not up)."""

    class Wide(HashEmbedder):
        dimension = 384  # the stores of this fixture are made for 384-number vectors

    replies = [drafted(CALCINED)]
    app = create_app(
        ApiSettings(data_dir=tmp_path / "data"),
        store=prooflayer_store,
        embedder=Wide(),
        client_factory=lambda: ScriptedClient(*replies),
    )
    http = TestClient(app)

    status = http.post("/v1/documents", content=FURNACE, params={"wait": "true"}).json()
    assert status["status"] == "done", status
    assert http.get("/health").json()["store"]["counts"]["documents"] == 1
    hits = http.post("/v1/search", json={"query": "nickel alumina", "mode": "hybrid"}).json()
    assert hits["items"][0]["document_id"] == status["document_id"]
    answer = http.post("/v1/ask", json={"question": QUESTION}).json()["answer"]
    assert answer["claims"][0]["support"] == "supported"
    assert http.get(f"/v1/answers/{answer['answer_id']}").status_code == 200


def test_the_database_setting_alone_opens_the_postgresql_store(postgres_url, tmp_path):
    """Nothing is handed in: the service has to open PostgreSQL by itself, from the setting.

    Every other test hands a ready store to `create_app`, so the few lines that build one
    from `PROOFLAYER_API_DATABASE_URL` had never run. They held an import that could not
    work (docs/prooflayer/DEBUGGING-NOTES.md, "The API could not start on PostgreSQL").
    """
    settings = ApiSettings(data_dir=tmp_path / "data", database_url=postgres_url)
    service = service_module.EngineService(settings)
    try:
        assert service.backend == "postgres"
        assert set(service.store.counts()) >= {"documents", "chunks"}
    finally:
        service.close()
