// The one place that talks to the service.
//
// Three rules live here, and the tests in client.test.ts hold them:
//
// 1. The access token is kept in a variable of this object and NOWHERE else: not in
//    localStorage, not in sessionStorage, not in a cookie this page can read. A script
//    that got into the page could read those. When the page is reloaded the variable is
//    gone, and `restore()` asks the service for a new token with the refresh cookie, which
//    page scripts cannot read at all (it is HttpOnly).
//
// 2. Only ONE refresh runs at a time. The service gives out a new refresh token each time
//    and treats a second use of an old one as theft: it ends the session, with no grace
//    period. Two requests that both find their token expired must therefore share one
//    refresh. Inside a tab that is the `refreshing` promise below; across tabs it is the
//    browser's Web Locks.
//
// 3. Every failure becomes one error class, `ApiError`, built from the service's one
//    error body. A screen never has to guess what shape an error has.
import type { paths } from "./schema";
import type {
  Answer,
  AskAccepted,
  AskIn,
  Claims,
  DocumentPassages,
  DocumentRecord,
  DocumentStatus,
  ErrorBody,
  Evidence,
  EvalComparison,
  EvalRun,
  EvalRuns,
  Job,
  Token,
  Upload,
  Usage,
  User,
} from "./types";

type Method = "get" | "post" | "delete";

// A route is a method and a path that the service's schema REALLY has. If a path below is
// misspelled, or the service drops it, `tsc` fails here: this is the check of the client
// against the OpenAPI schema.
type RouteOf<P extends keyof paths, M extends Method> = [NonNullable<paths[P][M]>] extends [never]
  ? never
  : readonly [M, P];
type Route = { [P in keyof paths]: { [M in Method]: RouteOf<P, M> }[Method] }[keyof paths];

export const ROUTES = {
  signUp: ["post", "/v1/auth/sign-up"],
  signIn: ["post", "/v1/auth/sign-in"],
  refresh: ["post", "/v1/auth/refresh"],
  signOut: ["post", "/v1/auth/sign-out"],
  me: ["get", "/v1/me"],
  listDocuments: ["get", "/v1/documents"],
  upload: ["post", "/v1/documents"],
  documentStatus: ["get", "/v1/documents/{document_id}/status"],
  documentPassages: ["get", "/v1/documents/{document_id}/passages"],
  deleteDocument: ["delete", "/v1/documents/{document_id}"],
  ask: ["post", "/v1/ask"],
  listAnswers: ["get", "/v1/answers"],
  answer: ["get", "/v1/answers/{answer_id}"],
  claims: ["get", "/v1/answers/{answer_id}/claims"],
  evidence: ["get", "/v1/answers/{answer_id}/evidence"],
  job: ["get", "/v1/jobs/{job_id}"],
  evalRuns: ["get", "/v1/admin/eval/runs"],
  evalRun: ["get", "/v1/admin/eval/runs/{run_id}"],
  evalCompare: ["get", "/v1/admin/eval/compare"],
  usage: ["get", "/v1/admin/usage"],
} as const satisfies Record<string, Route>;

export class ApiError extends Error {
  constructor(
    /** The HTTP status; 0 when no answer arrived at all. */
    readonly status: number,
    /** The service's own word for the failure, for example `invalid_credentials`. */
    readonly code: string,
    message: string,
    /** Shown to the person so they can quote it; the service logs the same id. */
    readonly requestId: string | null = null,
    /** From `Retry-After` on a 429: how many seconds to wait. */
    readonly retryAfterS: number | null = null,
    /** Which fields failed validation, in the service's words. */
    readonly fields: string[] = [],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** What an HTTP exchange came to, however it was made (fetch or XMLHttpRequest). */
interface Reply {
  status: number;
  text: string;
  header: (name: string) => string | null;
}

/** The small part of XMLHttpRequest the upload uses. A test hands in a stand-in. */
export interface UploadRequest {
  open(method: string, url: string): void;
  setRequestHeader(name: string, value: string): void;
  send(body: Blob): void;
  upload: { onprogress: ((event: { loaded: number; total: number }) => void) | null };
  onload: (() => void) | null;
  onerror: (() => void) | null;
  onabort: (() => void) | null;
  status: number;
  responseText: string;
  getResponseHeader(name: string): string | null;
}

export interface ClientOptions {
  /** Empty: the same origin as the page (the dev server passes /v1 on to the service). */
  baseUrl?: string;
  fetch?: typeof fetch;
  newUpload?: () => UploadRequest;
  /** Runs `work` while no other tab runs it. Default: the browser's Web Locks. */
  lock?: <T>(work: () => Promise<T>) => Promise<T>;
  /** Called when the service says the session is over and a refresh did not help. */
  onSignedOut?: () => void;
}

interface Call {
  params?: Record<string, string>;
  query?: Record<string, string | number | undefined>;
  json?: unknown;
  /** False for the routes that work without a token (sign-in, sign-up, refresh). */
  signed?: boolean;
}

function acrossTabs<T>(work: () => Promise<T>): Promise<T> {
  // Web Locks: the browser lets one tab at a time hold the lock of this name. A browser
  // without it (or a test) just runs the work; then two TABS could still collide.
  const locks = typeof navigator === "undefined" ? undefined : navigator.locks;
  return locks ? (locks.request("prooflayer-refresh", work) as Promise<T>) : work();
}

export class ApiClient {
  private accessToken: string | null = null;
  private refreshing: Promise<Token | null> | null = null;
  private readonly baseUrl: string;
  private readonly fetchIt: typeof fetch;
  private readonly newUpload: () => UploadRequest;
  private readonly lock: <T>(work: () => Promise<T>) => Promise<T>;
  onSignedOut: () => void;

  constructor(options: ClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/$/, "");
    // Bound late on purpose: `fetch` taken off `window` loses its `this` in some browsers.
    this.fetchIt = options.fetch ?? ((input, init) => fetch(input, init));
    this.newUpload = options.newUpload ?? (() => new XMLHttpRequest() as unknown as UploadRequest);
    this.lock = options.lock ?? acrossTabs;
    this.onSignedOut = options.onSignedOut ?? (() => undefined);
  }

  get isSignedIn(): boolean {
    return this.accessToken !== null;
  }

  // ------------------------------------------------------------------ sign-in

  signUp(email: string, password: string): Promise<User> {
    return this.call<User>(ROUTES.signUp, { json: { email, password }, signed: false });
  }

  async signIn(email: string, password: string): Promise<Token> {
    const token = await this.call<Token>(ROUTES.signIn, {
      json: { email, password },
      signed: false,
    });
    this.accessToken = token.access_token;
    return token;
  }

  /** After a page load: is there still a session? Null when there is none. */
  restore(): Promise<Token | null> {
    return this.refresh();
  }

  async signOut(): Promise<void> {
    try {
      // Sent WITH the token: the service ends the token's session and the cookie's.
      await this.send<void>(ROUTES.signOut, {}, false);
    } finally {
      // Whatever the service said, this page forgets the token.
      this.accessToken = null;
    }
  }

  me(): Promise<User> {
    return this.call<User>(ROUTES.me);
  }

  // ---------------------------------------------------------------- documents

  listDocuments(): Promise<DocumentRecord[]> {
    return this.call<DocumentRecord[]>(ROUTES.listDocuments, { query: { limit: 100 } });
  }

  documentStatus(documentId: string): Promise<DocumentStatus> {
    return this.call<DocumentStatus>(ROUTES.documentStatus, {
      params: { document_id: documentId },
    });
  }

  documentPassages(documentId: string, limit: number, offset: number): Promise<DocumentPassages> {
    return this.call<DocumentPassages>(ROUTES.documentPassages, {
      params: { document_id: documentId },
      query: { limit, offset },
    });
  }

  deleteDocument(documentId: string): Promise<void> {
    return this.call<void>(ROUTES.deleteDocument, { params: { document_id: documentId } });
  }

  /**
   * Send a file as the raw body of the request (that is what the service takes).
   * `onProgress` gets a number from 0 to 1 as the bytes leave this machine. `fetch` cannot
   * report that, so this one call uses XMLHttpRequest.
   */
  async upload(file: File, onProgress: (fraction: number) => void): Promise<Upload> {
    const url = this.url(ROUTES.upload[1], {}, { filename: file.name });
    let reply = await this.uploadOnce(url, file, onProgress);
    if (isExpired(reply) && (await this.refresh()) !== null) {
      reply = await this.uploadOnce(url, file, onProgress);
    }
    return this.read<Upload>(reply, true);
  }

  // ------------------------------------------------------------------ answers

  ask(body: AskIn): Promise<AskAccepted> {
    return this.call<AskAccepted>(ROUTES.ask, { json: body });
  }

  listAnswers(): Promise<Answer[]> {
    return this.call<Answer[]>(ROUTES.listAnswers, { query: { limit: 20 } });
  }

  answer(answerId: string): Promise<Answer> {
    return this.call<Answer>(ROUTES.answer, { params: { answer_id: answerId } });
  }

  claims(answerId: string): Promise<Claims> {
    return this.call<Claims>(ROUTES.claims, { params: { answer_id: answerId } });
  }

  evidence(answerId: string): Promise<Evidence> {
    return this.call<Evidence>(ROUTES.evidence, { params: { answer_id: answerId } });
  }

  job(jobId: string): Promise<Job> {
    return this.call<Job>(ROUTES.job, { params: { job_id: jobId } });
  }

  // ------------------------------------------------- evaluation (admins only)

  /** The runs EvalBench has registered. The service answers 403 to anybody but an admin. */
  evalRuns(): Promise<EvalRuns> {
    return this.call<EvalRuns>(ROUTES.evalRuns);
  }

  evalRun(runId: string): Promise<EvalRun> {
    return this.call<EvalRun>(ROUTES.evalRun, { params: { run_id: runId } });
  }

  evalCompare(a: string, b: string): Promise<EvalComparison> {
    return this.call<EvalComparison>(ROUTES.evalCompare, { query: { a, b } });
  }

  // ------------------------------------------- cost and latency (admins only)

  /**
   * What was recorded per user and day, and the latest rows. `days` is how far back the
   * per-day table goes (the service takes 1 to 90). Left out, the service uses its own
   * default, so the default is written down in one place only.
   */
  usage(days?: number): Promise<Usage> {
    return this.call<Usage>(ROUTES.usage, { query: { days } });
  }

  // ---------------------------------------------------------------- internals

  /** One request, and ONE more try after a refresh if the token had run out. */
  private async call<T>(route: Route, call: Call = {}): Promise<T> {
    const signed = call.signed ?? true;
    return this.send<T>(route, call, signed);
  }

  private async send<T>(route: Route, call: Call, mayRefresh: boolean): Promise<T> {
    let reply = await this.exchange(route, call);
    if (mayRefresh && isExpired(reply) && (await this.refresh()) !== null) {
      reply = await this.exchange(route, call);
    }
    return this.read<T>(reply, mayRefresh);
  }

  private refresh(): Promise<Token | null> {
    if (this.refreshing === null) {
      this.refreshing = this.lock(() => this.refreshOnce()).finally(() => {
        this.refreshing = null;
      });
    }
    return this.refreshing;
  }

  private async refreshOnce(): Promise<Token | null> {
    const reply = await this.exchange(ROUTES.refresh, {});
    if (reply.status === 401) {
      // No session (never signed in, signed out, or the session ran out). Not an error.
      this.accessToken = null;
      return null;
    }
    // Anything else that is not a 200 (the service is down, too many requests) is thrown:
    // the session may well be alive, so the person must not be told they are signed out.
    const token = this.read<Token>(reply, false);
    this.accessToken = token.access_token;
    return token;
  }

  private url(
    template: string,
    params: Record<string, string>,
    query: Record<string, string | number | undefined> = {},
  ): string {
    const path = template.replace(/\{(\w+)\}/g, (_, name: string) => {
      const value = params[name];
      if (value === undefined) throw new Error(`no value for {${name}} in ${template}`);
      return encodeURIComponent(value);
    });
    const search = new URLSearchParams();
    for (const [name, value] of Object.entries(query)) {
      if (value !== undefined) search.set(name, String(value));
    }
    const tail = search.toString();
    return `${this.baseUrl}${path}${tail ? `?${tail}` : ""}`;
  }

  private async exchange(route: Route, call: Call): Promise<Reply> {
    const [method, template] = route;
    const headers: Record<string, string> = { Accept: "application/json" };
    if (call.json !== undefined) headers["Content-Type"] = "application/json";
    if (this.accessToken !== null && route !== ROUTES.refresh) {
      headers.Authorization = `Bearer ${this.accessToken}`;
    }
    let response: Response;
    try {
      response = await this.fetchIt(this.url(template, call.params ?? {}, call.query), {
        method: method.toUpperCase(),
        headers,
        // `null`, not `undefined`: some fetch stand-ins tell the two apart.
        body: call.json === undefined ? null : JSON.stringify(call.json),
        // The refresh cookie only ever travels to /v1/auth. Every other route is
        // authorised by the token in the header and is sent no cookie at all.
        credentials: template.startsWith("/v1/auth/") ? "include" : "omit",
      });
    } catch {
      throw unreachable();
    }
    const text = await response.text();
    return { status: response.status, text, header: (name) => response.headers.get(name) };
  }

  private uploadOnce(url: string, file: File, onProgress: (f: number) => void): Promise<Reply> {
    return new Promise((resolve, reject) => {
      const request = this.newUpload();
      request.open("POST", url);
      request.setRequestHeader("Accept", "application/json");
      // The service reads the type from the BYTES, never from this header or the name.
      request.setRequestHeader("Content-Type", file.type || "application/octet-stream");
      if (this.accessToken !== null) {
        request.setRequestHeader("Authorization", `Bearer ${this.accessToken}`);
      }
      request.upload.onprogress = (event) => {
        if (event.total > 0) onProgress(Math.min(1, event.loaded / event.total));
      };
      request.onload = () =>
        resolve({
          status: request.status,
          text: request.responseText,
          header: (name) => request.getResponseHeader(name),
        });
      request.onerror = () => reject(unreachable());
      request.onabort = () => reject(new ApiError(0, "cancelled", "The upload was cancelled."));
      request.send(file);
    });
  }

  /** Turn a reply into its value, or throw the one error class. */
  private read<T>(reply: Reply, tellSignedOut: boolean): T {
    if (reply.status >= 200 && reply.status < 300) {
      if (reply.status === 204 || reply.text === "") return undefined as T;
      try {
        return JSON.parse(reply.text) as T;
      } catch {
        throw new ApiError(reply.status, "bad_reply", "The service sent an answer that is not JSON.");
      }
    }
    const error = toError(reply);
    if (tellSignedOut && isExpired(reply)) {
      this.accessToken = null;
      this.onSignedOut();
    }
    throw error;
  }
}

function unreachable(): ApiError {
  return new ApiError(0, "unreachable", "The service cannot be reached. Is it running?");
}

function isExpired(reply: Reply): boolean {
  // The service has ONE answer for "no token", "token ran out" and "signed out".
  return reply.status === 401 && toError(reply).code === "not_signed_in";
}

function toError(reply: Reply): ApiError {
  const retryAfter = Number(reply.header("Retry-After"));
  const wait = Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null;
  let body: ErrorBody | null = null;
  try {
    body = JSON.parse(reply.text) as ErrorBody;
  } catch {
    body = null;
  }
  const error = body?.error;
  if (!error || typeof error.code !== "string") {
    // Not the service's body: a proxy's own error page, for example.
    return new ApiError(
      reply.status,
      "http_error",
      `The service answered ${reply.status}.`,
      reply.header("X-Request-ID"),
      wait,
    );
  }
  const fields = (error.details ?? []).map((d) => [d.field, d.problem].filter(Boolean).join(": "));
  return new ApiError(
    reply.status,
    error.code,
    error.message,
    error.request_id ?? reply.header("X-Request-ID"),
    wait,
    fields,
  );
}
