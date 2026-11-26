// Who is signed in, for every screen.
import { type ReactNode, createContext, useContext, useEffect, useMemo, useState } from "react";
import { ApiClient } from "./api/client";
import type { User } from "./api/types";

type Session =
  | { state: "checking"; user: null; problem: null }
  | { state: "out"; user: null; problem: unknown }
  | { state: "in"; user: User; problem: null };

interface Auth {
  session: Session;
  client: ApiClient;
  signIn: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (auth === null) throw new Error("useAuth is used outside <AuthProvider>");
  return auth;
}

export function AuthProvider(props: { client: ApiClient; children: ReactNode }) {
  const { client } = props;
  const [session, setSession] = useState<Session>({ state: "checking", user: null, problem: null });

  useEffect(() => {
    // The service says "not signed in" and a refresh did not help: show the sign-in screen.
    client.onSignedOut = () => setSession({ state: "out", user: null, problem: null });
    let current = true;
    // On a page load the token is gone (it only ever lived in memory). Ask for a new one
    // with the refresh cookie. In development React runs this effect twice; the client
    // makes ONE request of the two (a second refresh would end the session).
    client.restore().then(
      (token) => {
        if (!current) return;
        if (token) setSession({ state: "in", user: token.user, problem: null });
        else setSession({ state: "out", user: null, problem: null });
      },
      (problem: unknown) => current && setSession({ state: "out", user: null, problem }),
    );
    return () => {
      current = false;
    };
  }, [client]);

  const auth = useMemo<Auth>(
    () => ({
      session,
      client,
      async signIn(email, password) {
        const token = await client.signIn(email, password);
        setSession({ state: "in", user: token.user, problem: null });
      },
      async signUp(email, password) {
        // Signing up makes the account and nothing else; sign in with it straight away.
        await client.signUp(email, password);
        const token = await client.signIn(email, password);
        setSession({ state: "in", user: token.user, problem: null });
      },
      async signOut() {
        try {
          await client.signOut();
        } finally {
          setSession({ state: "out", user: null, problem: null });
        }
      },
    }),
    [session, client],
  );

  return <AuthContext.Provider value={auth}>{props.children}</AuthContext.Provider>;
}
