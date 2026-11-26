import { useState } from "react";
import { useAuth } from "../auth";
import { Link, navigate } from "../router";
import { Empty, ErrorNote, Loading, StatusBadge, formatWhen, useLoad } from "../ui";

const QUESTION_MAX = 1000; // the service's limit (QUESTION_MAX_CHARS)

export function AskScreen() {
  const { client } = useAuth();
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<"pipeline" | "agent">("pipeline");
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const documents = useLoad(() => client.listDocuments(), "ask-documents");
  const answers = useLoad(() => client.listAnswers(), "ask-answers");

  const ready = documents.state === "ready" ? documents.data.filter((d) => d.status === "done") : [];

  async function onSubmit(event: { preventDefault: () => void }) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const accepted = await client.ask({ question, mode, document_ids: chosen });
      navigate(`/answers/${accepted.answer_id}?job=${accepted.job_id}`);
    } catch (problem) {
      setError(problem);
      setBusy(false);
    }
  }

  function toggle(documentId: string) {
    setChosen((old) =>
      old.includes(documentId) ? old.filter((id) => id !== documentId) : [...old, documentId],
    );
  }

  return (
    <>
      <h1>Ask a question</h1>
      {documents.state === "loading" && <Loading what="your documents" />}
      {documents.state === "error" && (
        <ErrorNote error={documents.error} onRetry={documents.reload} what="Your documents could not be loaded." />
      )}
      {documents.state === "ready" && ready.length === 0 && (
        <Empty title="There is nothing to ask yet.">
          <p>
            A question is answered from your own documents, and none has been read so far.{" "}
            <Link to="/">Upload a document</Link>
          </p>
        </Empty>
      )}
      {documents.state === "ready" && ready.length > 0 && (
        <form className="card" onSubmit={(event) => void onSubmit(event)}>
          <label htmlFor="question">Your question</label>
          <textarea
            id="question"
            rows={3}
            required
            minLength={3}
            maxLength={QUESTION_MAX}
            aria-describedby="question-hint"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
          />
          <p id="question-hint" className="muted small">
            The answer is made of single claims. Each one must quote a passage of your documents,
            and a checker compares the claim with its quote.
          </p>
          <fieldset>
            <legend>Which documents? (none ticked: all {ready.length})</legend>
            {ready.map((document) => (
              <label key={document.document_id} className="check">
                <input
                  type="checkbox"
                  checked={chosen.includes(document.document_id)}
                  onChange={() => toggle(document.document_id)}
                />{" "}
                {document.title}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend>How</legend>
            <label className="check">
              <input type="radio" name="mode" checked={mode === "pipeline"} onChange={() => setMode("pipeline")} />{" "}
              One pass (search, answer, check)
            </label>
            <label className="check">
              <input type="radio" name="mode" checked={mode === "agent"} onChange={() => setMode("agent")} />{" "}
              Agent (may search again, slower)
            </label>
          </fieldset>
          {error !== null && <ErrorNote error={error} what="The question was not accepted." />}
          <button type="submit" className="primary" disabled={busy}>
            {busy ? "Sending..." : "Ask"}
          </button>
        </form>
      )}

      <h2>Earlier questions</h2>
      {answers.state === "loading" && <Loading what="your questions" />}
      {answers.state === "error" && (
        <ErrorNote error={answers.error} onRetry={answers.reload} what="Your questions could not be loaded." />
      )}
      {answers.state === "ready" && answers.data.length === 0 && (
        <Empty title="You have not asked anything yet." />
      )}
      {answers.state === "ready" && answers.data.length > 0 && (
        <ul className="plain">
          {answers.data.map((answer) => (
            <li key={answer.answer_id}>
              <Link to={`/answers/${answer.answer_id}`}>{answer.question}</Link>{" "}
              <StatusBadge status={answer.status} />{" "}
              <span className="small muted">{formatWhen(answer.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
