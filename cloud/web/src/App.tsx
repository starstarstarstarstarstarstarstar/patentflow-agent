// The frame around every screen: which screen an address means, the navigation, sign-out.
import { useEffect, useRef } from "react";
import { useAuth } from "./auth";
import { Link, navigate, useLocation } from "./router";
import { AnswerScreen } from "./screens/AnswerScreen";
import { AskScreen } from "./screens/AskScreen";
import { DocumentScreen } from "./screens/DocumentScreen";
import { DocumentsScreen } from "./screens/DocumentsScreen";
import { SignInScreen } from "./screens/SignInScreen";
import { Empty, ErrorNote, Loading } from "./ui";

const ID = "[0-9a-f]{32}";

function screenFor(path: string, query: URLSearchParams) {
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
  else content = screenFor(path, query);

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
      <main id="main" tabIndex={-1} ref={main}>
        {content}
      </main>
    </>
  );
}
