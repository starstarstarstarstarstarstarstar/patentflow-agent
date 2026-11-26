// The evidence inspector: for ONE claim, the passage it quotes with the quote marked,
// the page, and what the checker said about it.
//
// It only shows what the service stored with the answer. It never decides anything: the
// verdict, the checks and "was the quote found" all come from the checker on the server.
import { useEffect, useRef } from "react";
import type { Claim, ClaimEvidence, Passage } from "../api/types";
import { highlightQuote } from "../highlight";
import { Link } from "../router";
import { SupportBadge } from "../ui";

function pagesOf(spans: { page_number: number }[]): number[] {
  return [...new Set(spans.map((span) => span.page_number))].sort((a, b) => a - b);
}

function QuoteCard(props: { evidence: ClaimEvidence; passage: Passage | undefined; number: number }) {
  const { evidence, passage } = props;
  // No span on the quote: the checker did NOT find these words in the passage it names.
  const foundByChecker = evidence.spans.length > 0;
  const quotePages = pagesOf(evidence.spans);
  const passagePages = pagesOf(passage?.spans ?? []);
  const text = passage?.text ?? null;
  const shown = text === null ? null : highlightQuote(text, evidence.quote);

  return (
    <article className="quote-card" aria-label={`Quote ${props.number}`}>
      <p className="small">
        <strong>
          {quotePages.length > 0
            ? `Page ${quotePages.join(", ")}`
            : passagePages.length > 0
              ? `Passage on page ${passagePages.join(", ")}`
              : "Page unknown"}
        </strong>
        {passage?.title && (
          <>
            {" · "}
            {passage.document_id ? (
              <Link to={`/documents/${passage.document_id}`}>{passage.title}</Link>
            ) : (
              passage.title
            )}
          </>
        )}
        {passage && passage.heading_path.length > 0 && (
          <span className="muted"> · {passage.heading_path.join(" > ")}</span>
        )}
      </p>

      {!foundByChecker && (
        <p className="warn" role="note">
          The checker did not find this quote in the passage it names. The model wrote:
        </p>
      )}
      {(!foundByChecker || shown === null || !shown.found) && (
        <blockquote className="model-quote">{evidence.quote}</blockquote>
      )}
      {passage && !passage.shown_to_model && (
        <p className="warn" role="note">
          The model cited a passage it was not shown.
        </p>
      )}
      {passage && passage.document_id === null && (
        <p className="muted small">The document this passage came from has been deleted since.</p>
      )}

      {shown === null ? (
        <p className="muted">The text of this passage is not stored with the answer.</p>
      ) : (
        <>
          {foundByChecker && !shown.found && (
            <p className="muted small">
              The checker found the quote, but this page could not place it in the passage below to
              mark it.
            </p>
          )}
          <p className="source-text" data-testid="passage-text">
            {shown.segments.map((segment, index) =>
              segment.marked ? <mark key={index}>{segment.text}</mark> : <span key={index}>{segment.text}</span>,
            )}
          </p>
        </>
      )}
    </article>
  );
}

export function EvidenceInspector(props: {
  claim: Claim;
  /** False: the checker threw the claim out and it is not part of the answer. */
  kept: boolean;
  passages: Passage[];
  onClose: () => void;
}) {
  const { claim, kept, passages, onClose } = props;
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    // Opened by a click on a claim: move the keyboard here, so the next Tab is inside.
    heading.current?.focus();
  }, []);

  const byChunk = new Map(passages.map((passage) => [passage.chunk_id, passage]));
  const failed = claim.checks.filter((check) => !check.passed).length;

  return (
    <aside
      className="inspector"
      aria-labelledby="inspector-title"
      onKeyDown={(event) => {
        if (event.key === "Escape") onClose();
      }}
    >
      <div className="inspector-head">
        <h2 id="inspector-title" tabIndex={-1} ref={heading}>
          Evidence
        </h2>
        <button type="button" className="quiet" onClick={onClose}>
          Close<span className="visually-hidden"> the evidence</span>
        </button>
      </div>

      <p className="claim-text">{claim.statement}</p>
      <p>
        <SupportBadge support={claim.support} />{" "}
        {!kept && <span className="badge withheld-badge">Withheld</span>}
      </p>
      {!kept && (
        <p className="warn" role="note">
          This claim is NOT part of the answer. The model wrote it and the checker threw it out; the
          reasons are below.
        </p>
      )}

      {/* The reasons come BEFORE the passage: they are a few short lines that explain the
          verdict, and a passage can be a screen long. Below it they were out of sight. */}
      <h3>The checker's reasons</h3>
      {claim.checks.length === 0 ? (
        <p className="muted">The checker recorded no single check for this claim.</p>
      ) : (
        <>
          <p className="small muted">
            {failed === 0
              ? `All ${claim.checks.length} checks passed.`
              : `${failed} of ${claim.checks.length} checks failed.`}
          </p>
          <ul className="checks">
            {claim.checks.map((check, index) => (
              <li key={`${check.name}:${index}`} className={check.passed ? "check-pass" : "check-fail"}>
                <span className="check-mark" aria-hidden="true">
                  {check.passed ? "✓" : "✗"}
                </span>
                <span>
                  <strong>{check.passed ? "Passed" : "Failed"}</strong>: <code>{check.name}</code>
                  {check.detail && <span className="check-detail"> {check.detail}</span>}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {claim.warnings.length > 0 && (
        <>
          <h3>Warnings</h3>
          <ul>
            {claim.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </>
      )}
      <h3>
        {claim.evidence.length === 1 ? "The quoted passage" : `The quoted passages (${claim.evidence.length})`}
      </h3>
      {claim.evidence.length === 0 ? (
        <p className="warn" role="note">
          This claim cites no passage.
        </p>
      ) : (
        claim.evidence.map((evidence, index) => (
          <QuoteCard
            key={`${evidence.chunk_id}:${index}`}
            evidence={evidence}
            passage={byChunk.get(evidence.chunk_id)}
            number={index + 1}
          />
        ))
      )}

      <p className="small muted">
        Judged by {claim.verifier ?? "an unnamed checker"}. The checker compares words and numbers by
        rule; it can be wrong in both directions.
      </p>
    </aside>
  );
}
