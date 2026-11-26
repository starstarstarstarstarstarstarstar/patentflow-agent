"""What the service accepts and returns, as Pydantic models.

Every request model is STRICT: a field that is not listed is refused (`extra="forbid"`), and
a value of the wrong type is refused instead of converted (`strict=True`: the text "5" is
not the number 5). A request that is almost right is usually a client bug or a probe, and
both are better answered with a clear 422 than guessed at.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from prooflayer_cloud.settings import (
    ASK_MAX_DOCUMENTS,
    EMAIL_MAX_CHARS,
    PASSWORD_MAX_CHARS,
    PASSWORD_MIN_CHARS,
    QUESTION_MAX_CHARS,
)

ID_PATTERN = r"^[0-9a-f]{32}$"
Id = Annotated[str, StringConstraints(pattern=ID_PATTERN)]

# Lower-cased and trimmed before it is checked, so one person cannot hold two accounts that
# differ only in capital letters. The pattern only asks for something@something.something:
# whether the address really receives mail is not checked (no mail is sent by this service).
# Printable ASCII only (`!-?A-~` is every such character except `@`): no zero byte or control
# character reaches the database, lower-casing cannot make the text longer than the column,
# and two addresses cannot differ only in look-alike letters of another alphabet. The price:
# an address with letters outside ASCII is refused.
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=EMAIL_MAX_CHARS,
        pattern=r"^[!-?A-~]+@[!-?A-~]+\.[!-?A-~]+$",
    ),
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def storable(text: str, *, what: str) -> str:
    """Refuse text that passes as a JSON string but cannot be stored or hashed.

    PostgreSQL refuses a zero byte inside text, and half of a two-part character (a "lone
    surrogate") cannot be turned into bytes at all. Both used to travel past validation and
    fail deeper down as a 500. Tab and line breaks are ordinary in a question and stay.
    """
    for char in text:
        code = ord(char)
        if (code < 32 and char not in "\t\n\r") or code == 127 or 0xD800 <= code <= 0xDFFF:
            raise ValueError(f"the {what} holds a character that cannot be stored")
    return text


def _storable_password(value: SecretStr) -> SecretStr:
    storable(value.get_secret_value(), what="password")
    return value


Password = Annotated[SecretStr, AfterValidator(_storable_password)]


class SignUpIn(StrictModel):
    email: Email
    # SecretStr: printing the model (in a log, in a traceback) shows ********, not the password.
    password: Password = Field(min_length=PASSWORD_MIN_CHARS, max_length=PASSWORD_MAX_CHARS)

    @model_validator(mode="after")
    def _password_is_not_the_email(self) -> SignUpIn:
        if self.password.get_secret_value().strip().lower() == self.email:
            raise ValueError("the password must not be the email address")
        return self


class SignInIn(StrictModel):
    email: Email
    # No minimum here on purpose: the rule for NEW passwords may change, and an old password
    # must still be able to sign in. The maximum stays (see PASSWORD_MAX_CHARS).
    password: Password = Field(min_length=1, max_length=PASSWORD_MAX_CHARS)


class UserOut(BaseModel):
    user_id: str
    email: str
    role: Literal["user", "admin"]
    is_active: bool
    created_at: datetime


class TokenOut(BaseModel):
    """The access token. The refresh token is NOT in this body: it travels in a cookie that
    scripts cannot read (docs/DECISIONS.md entry 24)."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds until the access token stops working")
    user: UserOut


class DocumentOut(BaseModel):
    document_id: str
    title: str
    source_name: str
    status: str = Field(description="queued, running, done, failed or cancelled (its ingest job)")
    created_at: datetime
    sha256: str | None = Field(None, description="SHA-256 of the file as it arrived")
    size_bytes: int | None = None
    media_type: str | None = Field(None, description="Read from the bytes, never from the name")
    error: str | None = Field(None, description="Why ingest failed or is waiting to try again")
    pages: int | None = None
    chunks: int | None = None
    vectors: int | None = Field(None, description="0: found by keyword search only")


class AskIn(StrictModel):
    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=3, max_length=QUESTION_MAX_CHARS),
        AfterValidator(lambda text: storable(text, what="question")),
    ]
    document_ids: list[Id] = Field(
        default_factory=list,
        max_length=ASK_MAX_DOCUMENTS,
        description="Ask only these documents of yours. Empty: all of your documents.",
    )
    mode: Literal["pipeline", "agent"] = "pipeline"

    @model_validator(mode="after")
    def _no_document_twice(self) -> AskIn:
        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("document_ids names a document twice")
        return self


class AskAccepted(BaseModel):
    answer_id: str
    job_id: str
    status: str = Field(description="`queued`: poll `GET /v1/jobs/{job_id}` until it ends")


class AnswerOut(BaseModel):
    answer_id: str
    question: str
    status: str
    request: dict[str, Any]
    body: dict[str, Any] | None
    created_at: datetime
    error: str | None = None


class JobOut(BaseModel):
    """A job as its owner sees it. The lock token is NOT here: it is the worker's own."""

    job_id: str
    kind: str
    status: str = Field(description="queued, running, done, failed or cancelled")
    subject_id: str = Field(description="The document (ingest) or the answer (ask) it works on")
    attempts: int = Field(description="Tries started so far")
    max_attempts: int | None = None
    error: str | None = Field(None, description="The last failure, in words")
    stage: str | None = Field(None, description="The part of the work going on right now")
    run_after: datetime | None = Field(None, description="A queued job is not tried before this")
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class UploadOut(BaseModel):
    document: DocumentOut
    job_id: str | None = Field(description="The ingest job to poll")
    duplicate: bool = Field(
        description="True: you already had this exact file; the document that exists is returned"
    )


class DocumentStatusOut(BaseModel):
    document: DocumentOut
    job: JobOut | None = Field(description="The newest ingest job of the document")


class OpenModel(BaseModel):
    """A part of an answer as the engine stored it.

    The fields the front end reads are NAMED here, so they are in the OpenAPI schema and the
    TypeScript types generated from it: a field renamed in the engine then fails a check
    instead of showing an empty box. Every other field passes through untouched
    (`extra="allow"`), so naming a field never hides one.
    """

    model_config = ConfigDict(extra="allow")


class SpanOut(OpenModel):
    document_id: str
    page_number: int
    char_start: int
    char_end: int


class CheckOut(OpenModel):
    """One rule of the support checker and what it found for this claim."""

    name: str
    passed: bool
    detail: str = ""


class ClaimEvidenceOut(OpenModel):
    chunk_id: str
    document_id: str = Field(description="The ENGINE's id; /evidence gives yours")
    quote: str
    spans: list[SpanOut] = Field(description="Empty: the quote was not found in the passage")


class ClaimOut(OpenModel):
    claim_id: str
    statement: str
    support: str = Field(description="supported, partial, unsupported, contradicted, unverified")
    evidence: list[ClaimEvidenceOut]
    checks: list[CheckOut]
    warnings: list[str]
    verifier: str | None = Field(description="Name and version of the checker that judged it")


class QuoteOut(OpenModel):
    claim_id: str
    claim_kept: bool = Field(description="False: the claim was withheld from the answer")
    support: str
    quote: str
    found_in_source: bool = Field(description="False: the quote is NOT in the passage it names")
    spans: list[SpanOut]


class ClaimsOut(BaseModel):
    """What a finished answer says, claim by claim, each with its quotes and its verdict."""

    answer_id: str
    question: str
    abstained: bool
    abstain_reason: str | None
    abstain_detail: str
    text: str
    support: str
    claims: list[ClaimOut] = Field(description="Kept: each with evidence, checks, verdict")
    dropped: list[ClaimOut] = Field(description="Made by the model and withheld, with why")


class PassageOut(BaseModel):
    chunk_id: str
    document_id: str | None = Field(description="YOUR document id; null if it is gone")
    title: str | None
    shown_to_model: bool = Field(description="False: the model cited a passage it was not shown")
    text: str | None
    heading_path: list[str]
    spans: list[SpanOut] = Field(description="Where the passage sits: page, characters")
    cited_by: list[str] = Field(description="Ids of the claims that quote this passage")
    quotes: list[QuoteOut] = Field(description="Each quote, its claim, and whether found")


class EvidenceOut(BaseModel):
    answer_id: str
    passages: list[PassageOut]


class DocumentPassageOut(BaseModel):
    """One passage (chunk) of a document, as the search and the model see it."""

    chunk_id: str
    ordinal: int = Field(description="Position in the document, from 0")
    kind: str = Field(description="text or table")
    text: str
    heading_path: list[str]
    pages: list[int] = Field(description="The page numbers the passage sits on, from 1")


class DocumentPassagesOut(BaseModel):
    document: DocumentOut
    total: int = Field(description="How many passages the document has in all")
    passages: list[DocumentPassageOut]


# What an admin sees: the same rows with the owner beside them.
class AdminDocumentOut(DocumentOut):
    owner_id: str


class AdminAnswerOut(AnswerOut):
    owner_id: str


class AdminJobOut(JobOut):
    owner_id: str


class UserPatch(StrictModel):
    role: Literal["user", "admin"] | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> UserPatch:
        if self.role is None and self.is_active is None:
            raise ValueError("give role, is_active, or both")
        return self


class Health(BaseModel):
    status: Literal["ok"]
    version: str
    migration: str
