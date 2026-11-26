// Small pieces every screen uses: the three states a screen can be in besides "here is
// your data" (loading, empty, failed), the status badges, and a hook that loads something.
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api/client";

export function Loading(props: { what: string }) {
  // role="status": a screen reader says the text when it appears, without stealing focus.
  return (
    <p className="state state-loading" role="status">
      <span className="spinner" aria-hidden="true" /> Loading {props.what}...
    </p>
  );
}

export function Empty(props: { title: string; children?: ReactNode }) {
  return (
    <div className="state state-empty">
      <p className="state-title">{props.title}</p>
      {props.children}
    </div>
  );
}

export function describeError(error: unknown): { message: string; requestId: string | null } {
  if (error instanceof ApiError) {
    const wait = error.retryAfterS === null ? "" : ` Try again in ${error.retryAfterS} s.`;
    const fields = error.fields.length > 0 ? ` (${error.fields.join("; ")})` : "";
    return { message: `${error.message}${fields}${wait}`, requestId: error.requestId };
  }
  return { message: "Something went wrong in the page itself.", requestId: null };
}

export function ErrorNote(props: { error: unknown; onRetry?: () => void; what?: string }) {
  const { message, requestId } = describeError(props.error);
  // role="alert": read out at once. The request id is what the service wrote in its log.
  return (
    <div className="state state-error" role="alert">
      <p className="state-title">{props.what ?? "That did not work."}</p>
      <p>{message}</p>
      {requestId && <p className="muted small">Request id: {requestId}</p>}
      {props.onRetry && (
        <button type="button" onClick={props.onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

const SUPPORT_WORDS: Record<string, string> = {
  supported: "Supported",
  partial: "Partly supported",
  unsupported: "Not supported",
  contradicted: "Contradicted",
  unverified: "Not checked",
};

/** The checker's verdict on a claim. Always a WORD, never colour alone. */
export function SupportBadge(props: { support: string }) {
  const known = props.support in SUPPORT_WORDS;
  return (
    <span className={`badge support-${known ? props.support : "unverified"}`}>
      {SUPPORT_WORDS[props.support] ?? props.support}
    </span>
  );
}

export function StatusBadge(props: { status: string }) {
  return <span className={`badge status-${props.status}`}>{props.status}</span>;
}

export type Loaded<T> =
  | { state: "loading"; data: null; error: null }
  | { state: "ready"; data: T; error: null }
  | { state: "error"; data: null; error: unknown };

/**
 * Load something when the screen opens, and again when `key` changes or `reload` is called.
 * The answer of a load that was overtaken by a newer one is thrown away: without that, a
 * slow first answer could overwrite a fast second one.
 */
export function useLoad<T>(load: () => Promise<T>, key: string): Loaded<T> & { reload: () => void } {
  const [result, setResult] = useState<Loaded<T>>({ state: "loading", data: null, error: null });
  const [turn, setTurn] = useState(0);
  const latest = useRef(load);
  latest.current = load;

  useEffect(() => {
    let current = true;
    setResult({ state: "loading", data: null, error: null });
    latest.current().then(
      (data) => current && setResult({ state: "ready", data, error: null }),
      (error: unknown) => current && setResult({ state: "error", data: null, error }),
    );
    return () => {
      current = false;
    };
  }, [key, turn]);

  const reload = useCallback(() => setTurn((n) => n + 1), []);
  return { ...result, reload };
}

/** Call `tick` every `ms` while `active` is true. Stops when the screen is left. */
export function usePolling(tick: () => void, ms: number, active: boolean): void {
  const latest = useRef(tick);
  latest.current = tick;
  useEffect(() => {
    if (!active) return undefined;
    const timer = window.setInterval(() => latest.current(), ms);
    return () => window.clearInterval(timer);
  }, [ms, active]);
}

export function formatWhen(iso: string): string {
  const when = new Date(iso);
  return Number.isNaN(when.getTime()) ? iso : when.toLocaleString();
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
}
