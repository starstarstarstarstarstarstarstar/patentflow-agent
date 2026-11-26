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
    status: str
    created_at: datetime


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
    status: str = Field(description="`queued`: the worker that answers it is a later step")


class AnswerOut(BaseModel):
    answer_id: str
    question: str
    status: str
    request: dict[str, Any]
    body: dict[str, Any] | None
    created_at: datetime


class JobOut(BaseModel):
    job_id: str
    kind: str
    status: str
    subject_id: str
    attempts: int
    error: str | None
    created_at: datetime
    updated_at: datetime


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
