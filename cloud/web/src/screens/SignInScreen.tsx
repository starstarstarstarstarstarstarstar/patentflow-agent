import { useState } from "react";
import { useAuth } from "../auth";
import { Link } from "../router";
import { ErrorNote } from "../ui";

// The same limit the service checks (PASSWORD_MIN_CHARS). Checking it here only saves a
// round trip; the service is still the one that decides.
const PASSWORD_MIN = 12;

export function SignInScreen(props: { mode: "sign-in" | "sign-up" }) {
  const { signIn, signUp } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const creating = props.mode === "sign-up";

  async function onSubmit(event: { preventDefault: () => void }) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await (creating ? signUp(email, password) : signIn(email, password));
      // On success the app shows the documents; this screen goes away.
    } catch (problem) {
      setError(problem);
      setBusy(false);
    }
  }

  return (
    <section className="card narrow" aria-labelledby="auth-title">
      <h1 id="auth-title">{creating ? "Create an account" : "Sign in"}</h1>
      <form onSubmit={(event) => void onSubmit(event)}>
        <label htmlFor="email">Email</label>
        <input
          id="email"
          type="email"
          autoComplete="username"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <label htmlFor="password">Password</label>
        <input
          id="password"
          type="password"
          autoComplete={creating ? "new-password" : "current-password"}
          required
          minLength={creating ? PASSWORD_MIN : 1}
          maxLength={128}
          aria-describedby={creating ? "password-hint" : undefined}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        {creating && (
          <p id="password-hint" className="muted small">
            At least {PASSWORD_MIN} characters. There is no password reset yet, so keep it.
          </p>
        )}
        {error !== null && (
          <ErrorNote
            error={error}
            what={creating ? "The account was not created." : "You are not signed in."}
          />
        )}
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "One moment..." : creating ? "Create the account" : "Sign in"}
        </button>
      </form>
      <p className="muted">
        {creating ? (
          <>
            Have an account already? <Link to="/sign-in">Sign in</Link>
          </>
        ) : (
          <>
            No account yet? <Link to="/sign-up">Create one</Link>
          </>
        )}
      </p>
    </section>
  );
}
