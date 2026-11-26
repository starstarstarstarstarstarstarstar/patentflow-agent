// The frame around every screen: which screen an address means, the navigation, sign-out.
import { useEffect, useRef } from "react";
import { useAuth } from "./auth";
import { Link, navigate, useLocation } from "./router";
import { AnswerScreen } from "./screens/AnswerScreen";
import { AskScreen } from "./screens/AskScreen";
import { DocumentScreen } from "./screens/DocumentScreen";
import { DocumentsScreen } from "./screens/DocumentsScreen";
import { EvaluationCompareScreen, EvaluationRunScreen, EvaluationScreen } from "./screens/EvaluationScreen";
import { SignInScreen } from "./screens/SignInScreen";
import { UsageScreen } from "./screens/UsageScreen";
import { Empty, ErrorNote, Loading } from "./ui";

const ID = "[0-9a-f]{32}";
// An EvalBench run id, for example rep-20261126T084153Z-6bbd6b.
const RUN = "(?:rep|rec)-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}";

function evaluationScreenFor(path: string, query: URLSearchParams, isAdmin: boolean) {
  if (!isAdmin) {
    // The service refuses these routes to anybody else (403). The page says so itself
    // instead of asking and showing the refusal.
    return <Empty title="The evaluation pages are for administrators." />;
  }
  if (path === "/evaluation") return <EvaluationScreen />;
  const run = new RegExp(`^/evaluation/runs/(${RUN})$`).exec(path);
  if (run?.[1]) return <EvaluationRunScreen runId={run[1]} />;
  const [a, b] = [query.get("a") ?? "", query.get("b") ?? ""];
  const isRun = new RegExp(`^${RUN}$`);
  if (path === "/evaluation/compare" && isRun.test(a) && isRun.test(b)) {
    return <EvaluationCompareScreen a={a} b={b} />;
  }
  return (
    <Empty title="There is no evaluation page at this address.">
      <p>
        <Link to="/evaluation">Go to the runs</Link>
      </p>
    </Empty>
  );
}

function screenFor(path: string, query: URLSearchParams, isAdmin: boolean) {
  if (path === "/evaluation" || path.startsWith("/evaluation/")) {
    return evaluationScreenFor(path, query, isAdmin);
  }
  if (path === "/usage") {
    // Same reason as the evaluation pages: the service answers 403 to anybody else, so the
    // page says who it is for and does not ask at all.
    if (!isAdmin) return <Empty title="The cost and latency page is for administrators." />;
    return <UsageScreen />;
  }
  if (path === "/" || path === "/documents") return <DocumentsScreen />;
  if (path === "/ask") return <AskScreen />;
  const document = new RegExp(`^/documents/(${ID})$`).exec(path);
  if (document?.[1]) return <DocumentScreen documentId={document[1]} />;
  const answer = new RegExp(`^/answers/(${ID})$`).exec(path);
  if (answer?.[1]) return <AnswerScreen answerId={answer[1]} jobId={query.get("job")} />;
  return (
    <Empty title="There is no page at this address.">
      <p>
        <Link to="/">Go to your documents</Link>
      </p>
    </Empty>
  );
}

export function App() {
  const { session, signOut } = useAuth();
  const { path, query } = useLocation();
  const main = useRef<HTMLElement>(null);

  const signedIn = session.state === "in";
  const onAuthPage = path === "/sign-in" || path === "/sign-up";
  // Only decides what is DRAWN. Who may read the figures is decided by the service.
  const isAdmin = session.state === "in" && session.user.role === "admin";

  useEffect(() => {
    // Send people where their session says they belong.
    if (session.state === "out" && !onAuthPage) navigate("/sign-in", { replace: true });
    if (session.state === "in" && onAuthPage) navigate("/", { replace: true });
  }, [session.state, onAuthPage]);

  useEffect(() => {
    // After a move to another screen, put the keyboard at the top of the new content.
    // Without this a keyboard user stays on a link that is no longer the current page.
    main.current?.focus();
  }, [path]);

  let content;
  if (session.state === "checking") content = <Loading what="your session" />;
  else if (!signedIn) {
    content = (
      <>
        {session.problem !== null && (
          <ErrorNote error={session.problem} what="Your session could not be checked." />
        )}
        {/* `key`: React keeps a component's state while the SAME component stays on the
            page. Sign-in and sign-up are one component in two modes, so without a key the
            text typed and the error shown in one form stayed on the page in the other.
            A different key makes React throw the old form away and start a new one. */}
        <SignInScreen
          key={path === "/sign-up" ? "sign-up" : "sign-in"}
          mode={path === "/sign-up" ? "sign-up" : "sign-in"}
        />
      </>
    );
  } else if (onAuthPage) content = <Loading what="your documents" />;
  else content = screenFor(path, query, isAdmin);

  return (
    <>
      <a className="skip" href="#main">
        Skip to the content
      </a>
      <header className="top">
        <span className="brand">ProofLayer Cloud</span>
        {signedIn && (
          <nav aria-label="Main">
            <Link
              to="/"
              className={path === "/" || path.startsWith("/documents") ? "current" : undefined}
            >
              Documents
            </Link>
            <Link
              to="/ask"
              className={path === "/ask" || path.startsWith("/answers") ? "current" : undefined}
            >
              Ask
            </Link>
            {isAdmin && (
              <Link to="/evaluation" className={path.startsWith("/evaluation") ? "current" : undefined}>
                Evaluation
              </Link>
            )}
            {isAdmin && (
              <Link to="/usage" className={path === "/usage" ? "current" : undefined}>
                Cost and latency
              </Link>
            )}
          </nav>
        )}
        {signedIn && (
          <div className="who">
            <span className="muted">{session.user.email}</span>
            <button type="button" className="quiet" onClick={() => void signOut()}>
              Sign out
            </button>
          </div>
        )}
      </header>
      {/* The cost and latency tables have 12 and 14 columns: that one page gets more width. */}
      <main id="main" tabIndex={-1} ref={main} className={path === "/usage" ? "wide" : undefined}>
        {content}
      </main>
    </>
  );
}
