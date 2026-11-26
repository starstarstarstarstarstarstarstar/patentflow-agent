import { useEffect, useRef, useState } from "react";
import { type DocumentRecord, ENDED, type Job } from "../api/types";
import { useAuth } from "../auth";
import { Link } from "../router";
import {
  Empty,
  ErrorNote,
  Loading,
  StatusBadge,
  formatBytes,
  formatWhen,
  useLoad,
  usePolling,
} from "../ui";

type UploadState =
  | { state: "idle" }
  | { state: "sending"; name: string; fraction: number }
  | { state: "sent"; name: string; duplicate: boolean }
  | { state: "failed"; name: string; error: unknown };

function UploadForm(props: { onUploaded: () => void }) {
  const { client } = useAuth();
  const [upload, setUpload] = useState<UploadState>({ state: "idle" });
  const input = useRef<HTMLInputElement>(null);

  async function onSubmit(event: { preventDefault: () => void }) {
    event.preventDefault();
    const file = input.current?.files?.[0];
    if (!file) return;
    setUpload({ state: "sending", name: file.name, fraction: 0 });
    try {
      const done = await client.upload(file, (fraction) =>
        setUpload({ state: "sending", name: file.name, fraction }),
      );
      setUpload({ state: "sent", name: file.name, duplicate: done.duplicate });
      if (input.current) input.current.value = "";
      props.onUploaded();
    } catch (error) {
      setUpload({ state: "failed", name: file.name, error });
    }
  }

  const percent = upload.state === "sending" ? Math.round(upload.fraction * 100) : 0;
  return (
    <form className="card upload" onSubmit={(event) => void onSubmit(event)}>
      <label htmlFor="file">Add a document (PDF, plain text or patent XML, up to 25 MiB)</label>
      <div className="row">
        <input id="file" type="file" ref={input} required disabled={upload.state === "sending"} />
        <button type="submit" className="primary" disabled={upload.state === "sending"}>
          Upload
        </button>
      </div>
      {upload.state === "sending" && (
        <div className="progress" role="status">
          <progress value={upload.fraction} max={1} aria-label={`Uploading ${upload.name}`} />
          <span>
            Sending {upload.name}: {percent}%
          </span>
        </div>
      )}
      {upload.state === "sent" && (
        <p className="note" role="status">
          {upload.duplicate
            ? `You already have this exact file (${upload.name}). Nothing was added.`
            : `${upload.name} arrived. It is being read now; its status is in the list below.`}
        </p>
      )}
      {upload.state === "failed" && (
        <ErrorNote error={upload.error} what={`${upload.name} was not uploaded.`} />
      )}
    </form>
  );
}

function DeleteButton(props: { document: DocumentRecord; onDeleted: () => void }) {
  const { client } = useAuth();
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const button = useRef<HTMLButtonElement>(null);
  const wasAsking = useRef(false);

  useEffect(() => {
    // "Keep" removes the two buttons the keyboard was on. Put it back on Delete, or a
    // keyboard user is left nowhere and has to start again from the top of the page.
    if (wasAsking.current && !asking) button.current?.focus();
    wasAsking.current = asking;
  }, [asking]);

  async function remove() {
    try {
      await client.deleteDocument(props.document.document_id);
      props.onDeleted();
    } catch (problem) {
      setError(problem);
      setAsking(false);
    }
  }

  if (error !== null) return <ErrorNote error={error} what="Not deleted." />;
  if (!asking) {
    return (
      <button type="button" className="quiet danger" ref={button} onClick={() => setAsking(true)}>
        Delete<span className="visually-hidden"> {props.document.title}</span>
      </button>
    );
  }
  // Two steps, in the page itself: a delete removes the file and its passages for good.
  // The keyboard lands on "Keep", so pressing Enter twice by habit deletes nothing.
  return (
    <span className="confirm" role="group" aria-label={`Delete ${props.document.title}?`}>
      Delete for good?{" "}
      <button type="button" className="quiet" autoFocus onClick={() => setAsking(false)}>
        Keep
      </button>{" "}
      <button type="button" className="danger" onClick={() => void remove()}>
        Yes, delete
      </button>
    </span>
  );
}

/** What the ingest job says about a document that is not finished (or failed). */
function JobLine(props: { document: DocumentRecord; job: Job | undefined }) {
  const { document, job } = props;
  if (document.status === "failed") {
    return <span className="small bad">Failed: {document.error ?? job?.error ?? "no reason given"}</span>;
  }
  if (ENDED.has(document.status)) return null;
  const tries = job?.max_attempts ? `try ${Math.max(job.attempts, 1)} of ${job.max_attempts}` : "";
  const parts = [job?.stage, tries, job?.error ? `last problem: ${job.error}` : ""].filter(Boolean);
  return <span className="small muted">{parts.length > 0 ? parts.join(", ") : "waiting for the worker"}</span>;
}

export function DocumentsScreen() {
  const { client } = useAuth();
  const [jobs, setJobs] = useState<Record<string, Job>>({});
  const [documents, setDocuments] = useState<DocumentRecord[] | null>(null);
  const loaded = useLoad(async () => {
    const list = await client.listDocuments();
    setDocuments(list);
    return list;
  }, "documents");

  const waiting = (documents ?? []).filter((d) => !ENDED.has(d.status));
  usePolling(
    () => {
      // Ask for the job of each document that is still being read, and keep the newest
      // answer. A failed poll is not shown: the next one comes in a moment.
      for (const document of waiting) {
        client.documentStatus(document.document_id).then(
          (status) => {
            setDocuments(
              (old) =>
                old?.map((d) => (d.document_id === document.document_id ? status.document : d)) ??
                null,
            );
            const job = status.job;
            if (job) setJobs((old) => ({ ...old, [document.document_id]: job }));
          },
          () => undefined,
        );
      }
    },
    1000,
    waiting.length > 0,
  );

  return (
    <>
      <h1>Documents</h1>
      <UploadForm onUploaded={loaded.reload} />
      {loaded.state === "loading" && documents === null && <Loading what="your documents" />}
      {loaded.state === "error" && (
        <ErrorNote error={loaded.error} onRetry={loaded.reload} what="Your documents could not be loaded." />
      )}
      {documents !== null && loaded.state !== "error" && documents.length === 0 && (
        <Empty title="You have no documents yet.">
          <p>Upload one above. When it has been read you can ask questions about it.</p>
        </Empty>
      )}
      {documents !== null && loaded.state !== "error" && documents.length > 0 && (
        <table className="list">
          <caption className="visually-hidden">Your documents</caption>
          <thead>
            <tr>
              <th scope="col">Document</th>
              <th scope="col">Status</th>
              <th scope="col">Pages</th>
              <th scope="col">Passages</th>
              <th scope="col">Size</th>
              <th scope="col">Added</th>
              <th scope="col">
                <span className="visually-hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {documents.map((document) => (
              <tr key={document.document_id}>
                <th scope="row">
                  <Link to={`/documents/${document.document_id}`}>{document.title}</Link>
                  {document.source_name !== document.title && (
                    <div className="small muted">{document.source_name}</div>
                  )}
                </th>
                <td>
                  <StatusBadge status={document.status} />{" "}
                  <JobLine document={document} job={jobs[document.document_id]} />
                </td>
                <td>{document.pages ?? ""}</td>
                <td>{document.chunks ?? ""}</td>
                <td>{formatBytes(document.size_bytes)}</td>
                <td>{formatWhen(document.created_at)}</td>
                <td>
                  <DeleteButton document={document} onDeleted={loaded.reload} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
