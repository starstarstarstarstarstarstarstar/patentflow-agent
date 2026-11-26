import { useRef, useState } from "react";
import { ApiError } from "../api/client";
import { type Claim, type Claims, ENDED, type Evidence, type Job } from "../api/types";
import { useAuth } from "../auth";
import { EvidenceInspector } from "../components/EvidenceInspector";
import { Link } from "../router";
import { Empty, ErrorNote, Loading, StatusBadge, SupportBadge, useLoad, usePolling } from "../ui";

function ClaimButton(props: {
  claim: Claim;
  kept: boolean;
  selected: boolean;
  onSelect: (claim: Claim, button: HTMLButtonElement) => void;
}) {
  const { claim, kept } = props;
  const quotes = claim.evidence.length;
  return (
    <li>
      <button
        type="button"
        className={`claim${kept ? "" : " withheld"}`}
        aria-pressed={props.selected}
        onClick={(event) => props.onSelect(claim, event.currentTarget)}
      >
        <span className="claim-badges">
          <SupportBadge support={claim.support} />
          {!kept && <span className="badge withheld-badge">Withheld</span>}
        </span>
        <span className="claim-text">{claim.statement}</span>
        <span className="small muted">
          {quotes === 0 ? "cites no passage" : quotes === 1 ? "1 quote" : `${quotes} quotes`} · open the
          evidence
        </span>
      </button>
    </li>
  );
}

/** A finished answer: its claims, the withheld ones, and the inspector beside them. */
export function AnswerBody(props: { claims: Claims; evidence: Evidence }) {
  const { claims, evidence } = props;
  const [selected, setSelected] = useState<{ claim: Claim; kept: boolean } | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);

  function select(kept: boolean) {
    return (claim: Claim, button: HTMLButtonElement) => {
      opener.current = button;
      setSelected({ claim, kept });
    };
  }

  function close() {
    setSelected(null);
    // Give the keyboard back to the claim that opened the inspector.
    opener.current?.focus();
  }

  return (
    <div className={`answer${selected ? " with-inspector" : ""}`}>
      <div className="answer-main">
        {claims.abstained && (
          <div className="state state-empty" role="status">
            <p className="state-title">No answer was given.</p>
            <p>
              {claims.abstain_detail || "The passages found did not answer the question."}
              {claims.abstain_reason && <span className="muted"> (reason: {claims.abstain_reason})</span>}
            </p>
          </div>
        )}

        <h2>Claims in the answer ({claims.claims.length})</h2>
        {claims.claims.length === 0 ? (
          <p className="muted">No claim passed the checker.</p>
        ) : (
          <ul className="claims">
            {claims.claims.map((claim) => (
              <ClaimButton
                key={claim.claim_id}
                claim={claim}
                kept
                selected={selected?.claim.claim_id === claim.claim_id}
                onSelect={select(true)}
              />
            ))}
          </ul>
        )}

        {/* Always on the page, also when it is empty: what the checker threw out is part
            of the answer's story, and hiding it would make the answer look surer than it is. */}
        <h2>Withheld by the checker ({claims.dropped.length})</h2>
        {claims.dropped.length === 0 ? (
          <p className="muted">The model made no claim that the checker threw out.</p>
        ) : (
          <>
            <p className="muted">
              The model wrote these too. The checker did not find them supported by their quotes, so
              they are not part of the answer. They are shown so you can see what was left out and why.
            </p>
            <ul className="claims">
              {claims.dropped.map((claim) => (
                <ClaimButton
                  key={claim.claim_id}
                  claim={claim}
                  kept={false}
                  selected={selected?.claim.claim_id === claim.claim_id}
                  onSelect={select(false)}
                />
              ))}
            </ul>
          </>
        )}
      </div>
      {selected && (
        <EvidenceInspector
          key={selected.claim.claim_id}
          claim={selected.claim}
          kept={selected.kept}
          passages={evidence.passages}
          onClose={close}
        />
      )}
    </div>
  );
}

export function AnswerScreen(props: { answerId: string; jobId: string | null }) {
  const { client } = useAuth();
  const [job, setJob] = useState<Job | null>(null);
  const answer = useLoad(() => client.answer(props.answerId), props.answerId);
  const status = answer.state === "ready" ? answer.data.status : null;
  const waiting = status !== null && !ENDED.has(status);

  usePolling(
    () => {
      // The job says which part of the work is going on; the answer says when it is over.
      if (props.jobId) client.job(props.jobId).then(setJob, () => undefined);
      client.answer(props.answerId).then(
        (now) => ENDED.has(now.status) && answer.reload(),
        () => undefined,
      );
    },
    1000,
    waiting,
  );

  const done = status === "done";
  const detail = useLoad(
    async () => (done ? Promise.all([client.claims(props.answerId), client.evidence(props.answerId)]) : null),
    `${props.answerId}:${String(done)}`,
  );

  if (answer.state === "loading") return <Loading what="the answer" />;
  if (answer.state === "error") {
    const gone = answer.error instanceof ApiError && answer.error.status === 404;
    return gone ? (
      <Empty title="You have no answer with this id.">
        <p>
          <Link to="/ask">Ask a question</Link>
        </p>
      </Empty>
    ) : (
      <ErrorNote error={answer.error} onRetry={answer.reload} what="The answer could not be loaded." />
    );
  }

  return (
    <>
      <p>
        <Link to="/ask">&larr; Ask</Link>
      </p>
      <p className="small muted">Question</p>
      <h1>{answer.data.question}</h1>
      <p>
        <StatusBadge status={answer.data.status} />
      </p>
      {waiting && (
        <p className="state state-loading" role="status">
          <span className="spinner" aria-hidden="true" /> Working on it
          {job?.stage ? `: ${job.stage}` : ""}
          {job && job.attempts > 1 ? ` (try ${job.attempts} of ${job.max_attempts ?? "?"})` : ""}. This page
          updates by itself.
        </p>
      )}
      {(status === "failed" || status === "cancelled") && (
        <div className="state state-error" role="alert">
          <p className="state-title">This question was not answered.</p>
          <p>{answer.data.error ?? `Its job is ${status}.`}</p>
          <p>
            <Link to="/ask">Ask again</Link>
          </p>
        </div>
      )}
      {done && detail.state === "loading" && <Loading what="the claims and their evidence" />}
      {done && detail.state === "error" && (
        <ErrorNote error={detail.error} onRetry={detail.reload} what="The claims could not be loaded." />
      )}
      {done && detail.state === "ready" && detail.data !== null && (
        <AnswerBody claims={detail.data[0]} evidence={{ ...detail.data[1] }} />
      )}
    </>
  );
}
