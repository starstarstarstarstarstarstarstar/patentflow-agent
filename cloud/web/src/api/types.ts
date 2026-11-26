// Short names for the shapes the service sends. Every one of them comes from schema.d.ts,
// which is GENERATED from the service's OpenAPI schema (`pnpm run generate`). Nothing here
// is written by hand, so a field the service renames stops this project from compiling.
import type { components } from "./schema";

type Schemas = components["schemas"];

export type User = Schemas["UserOut"];
export type Token = Schemas["TokenOut"];
export type DocumentRecord = Schemas["DocumentOut"];
export type DocumentStatus = Schemas["DocumentStatusOut"];
export type DocumentPassages = Schemas["DocumentPassagesOut"];
export type DocumentPassage = Schemas["DocumentPassageOut"];
export type Upload = Schemas["UploadOut"];
export type Job = Schemas["JobOut"];
export type AskIn = Schemas["AskIn"];
export type AskAccepted = Schemas["AskAccepted"];
export type Answer = Schemas["AnswerOut"];
export type Claims = Schemas["ClaimsOut"];
export type Claim = Schemas["ClaimOut"];
export type ClaimEvidence = Schemas["ClaimEvidenceOut"];
export type Check = Schemas["CheckOut"];
export type Evidence = Schemas["EvidenceOut"];
export type Passage = Schemas["PassageOut"];
export type Quote = Schemas["QuoteOut"];
export type ErrorBody = Schemas["ErrorBody"];

// The evaluation dashboard (administrators only).
export type EvalRuns = Schemas["RunsOut"];
export type EvalRunLine = Schemas["RunLine"];
export type EvalRun = Schemas["RunOut"];
export type EvalComparison = Schemas["ComparisonOut"];
export type Figure = Schemas["FigureOut"];
export type Limits = Schemas["LimitsOut"];
export type RetrievalBlock = Schemas["RetrievalBlockOut"];

// Cost and latency (administrators only).
export type Usage = Schemas["UsageOut"];
export type UsageDay = Schemas["UsageDayOut"];
export type UsageSpan = Schemas["UsageSpanOut"];

/** A job or a document in one of these states will not change by itself any more. */
export const ENDED = new Set(["done", "failed", "cancelled"]);
