import { useState } from "react";
import { ApiError } from "../api/client";
import { type DocumentPassage, ENDED } from "../api/types";
import { useAuth } from "../auth";
import { Link } from "../router";
import { Empty, ErrorNote, Loading, StatusBadge, formatBytes, formatWhen, useLoad, usePolling } from "../ui";

const PAGE = 20;

function Passages(props: { documentId: string }) {
  const { client } = useAuth();
  const [more, setMore] = useState<DocumentPassage[]>([]);
  const [moreError, setMoreError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const first = useLoad(() => client.documentPassages(props.documentId, PAGE, 0), props.documentId);

  if (first.state === "loading") return <Loading what="the text" />;
  if (first.state === "error") {
    return <ErrorNote error={first.error} onRetry={first.reload} what="The text could not be loaded." />;
  }
  const passages = [...first.data.passages, ...more];
  if (first.data.total === 0) {
    return <Empty title="No text was found in this document." />;
  }

  async function loadMore() {
    setBusy(true);
    setMoreError(null);
    try {
      const next = await client.documentPassages(props.documentId, PAGE, passages.length);
      setMore((old) => [...old, ...next.passages]);
    } catch (error) {
      setMoreError(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="muted">
        Showing {passages.length} of {first.data.total} passages. A passage is the unit the search
        finds and the model is shown.
      </p>
      <ol className="passages">
        {passages.map((passage) => (
          <li key={passage.chunk_id} className="passage" id={`passage-${passage.chunk_id}`}>
            <p className="small muted">
              {passage.pages.length > 0 ? `Page ${passage.pages.join(", ")}` : "Page unknown"}
              {passage.heading_path.length > 0 && ` · ${passage.heading_path.join(" > ")}`}
              {passage.kind !== "text" && ` · ${passage.kind}`}
            </p>
            <p className="source-text">{passage.text}</p>
          </li>
        ))}
      </ol>
      {moreError !== null && <ErrorNote error={moreError} what="The next passages could not be loaded." />}
      {passages.length < first.data.total && (
        <button type="button" onClick={() => void loadMore()} disabled={busy}>
          {busy ? "Loading..." : `Show ${Math.min(PAGE, first.data.total - passages.length)} more`}
        </button>
      )}
    </>
  );
}

export function DocumentScreen(props: { documentId: string }) {
  const { client } = useAuth();
  const status = useLoad(() => client.documentStatus(props.documentId), props.documentId);
  const waiting = status.state === "ready" && !ENDED.has(status.data.document.status);
  usePolling(status.reload, 1500, waiting);

  if (status.state === "loading") return <Loading what="the document" />;
  if (status.state === "error") {
    const gone = status.error instanceof ApiError && status.error.status === 404;
    return gone ? (
      <Empty title="You have no document with this id.">
        <p>
          It may have been deleted. <Link to="/">Back to your documents</Link>
        </p>
      </Empty>
    ) : (
      <ErrorNote error={status.error} onRetry={status.reload} what="The document could not be loaded." />
    );
  }

  const { document, job } = status.data;
  return (
    <>
      <p>
        <Link to="/">&larr; Documents</Link>
      </p>
      <h1>{document.title}</h1>
      <dl className="facts">
        <div>
          <dt>Status</dt>
          <dd>
            <StatusBadge status={document.status} />
          </dd>
        </div>
        <div>
          <dt>File</dt>
          <dd>
            {document.source_name} ({document.media_type ?? "type unknown"}, {formatBytes(document.size_bytes)})
          </dd>
        </div>
        <div>
          <dt>Pages</dt>
          <dd>{document.pages ?? "not read yet"}</dd>
        </div>
        <div>
          <dt>Passages</dt>
          <dd>{document.chunks ?? "not read yet"}</dd>
        </div>
        <div>
          <dt>Added</dt>
          <dd>{formatWhen(document.created_at)}</dd>
        </div>
      </dl>
      {document.status === "done" && <Passages documentId={props.documentId} />}
      {waiting && (
        <p className="state state-loading" role="status">
          <span className="spinner" aria-hidden="true" /> The document is being read
          {job?.stage ? ` (${job.stage})` : ""}. This page updates by itself.
        </p>
      )}
      {(document.status === "failed" || document.status === "cancelled") && (
        <div className="state state-error" role="alert">
          <p className="state-title">This document was not read.</p>
          <p>{document.error ?? job?.error ?? `Its ingest job is ${document.status}.`}</p>
        </div>
      )}
    </>
  );
}
