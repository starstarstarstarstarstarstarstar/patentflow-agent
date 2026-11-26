// The API client, with a pretend `fetch`. No server, no browser: each test says what the
// service would answer and looks at what the client sent and did.
import { describe, expect, it, vi } from "vitest";
import schema from "../../openapi.json";
import { ApiClient, ApiError, ROUTES, type UploadRequest } from "./client";

interface Sent {
  method: string;
  url: string;
  headers: Record<string, string>;
  body: string | null;
  credentials: string | undefined;
}

type Answer = { status: number; json?: unknown; headers?: Record<string, string> };

const TOKEN = (name: string) => ({
  access_token: name,
  token_type: "bearer",
  expires_in: 900,
  user: { user_id: "u".repeat(32), email: "ada@example.org", role: "user", is_active: true, created_at: "2026-01-01T00:00:00Z" },
});
const NOT_SIGNED_IN: Answer = {
  status: 401,
  json: { error: { code: "not_signed_in", message: "Sign in to use this route.", details: [], request_id: "req-1" } },
};

/** A pretend service: `answer` decides what each request gets. Every request is recorded. */
function pretend(answer: (sent: Sent) => Answer | Promise<Answer>) {
  const sent: Sent[] = [];
  const fetchIt = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const record: Sent = {
      method: init?.method ?? "GET",
      url: String(input),
      headers: (init?.headers ?? {}) as Record<string, string>,
      body: typeof init?.body === "string" ? init.body : null,
      credentials: init?.credentials,
    };
    sent.push(record);
    const reply = await answer(record);
    const body = reply.status === 204 || reply.json === undefined ? null : JSON.stringify(reply.json);
    return new Response(body, { status: reply.status, headers: reply.headers });
  }) as typeof fetch;
  // `lock` just runs the work: Web Locks do not exist in the test environment.
  const client = new ApiClient({ fetch: fetchIt, lock: (work) => work() });
  return { client, sent };
}

describe("signing in", () => {
  it("keeps the token in memory and sends it as a Bearer header", async () => {
    const { client, sent } = pretend((s) =>
      s.url.endsWith("/sign-in") ? { status: 200, json: TOKEN("pla_one") } : { status: 200, json: [] },
    );
    expect(client.isSignedIn).toBe(false);
    await client.signIn("ada@example.org", "a long password");
    await client.listDocuments();

    expect(client.isSignedIn).toBe(true);
    expect(sent[0]?.body).toBe(JSON.stringify({ email: "ada@example.org", password: "a long password" }));
    expect(sent[0]?.headers.Authorization).toBeUndefined();
    expect(sent[1]?.headers.Authorization).toBe("Bearer pla_one");
  });

  it("writes the token nowhere a script could find it later", async () => {
    const { client } = pretend(() => ({ status: 200, json: TOKEN("pla_secret") }));
    await client.signIn("ada@example.org", "a long password");

    const stored = JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage });
    expect(stored).not.toContain("pla_secret");
    expect(document.cookie).not.toContain("pla_secret");
  });

  it("sends the cookie to the sign-in routes only", async () => {
    const { client, sent } = pretend((s) =>
      s.url.includes("/v1/auth/") ? { status: 200, json: TOKEN("pla_one") } : { status: 200, json: [] },
    );
    await client.signIn("ada@example.org", "a long password");
    await client.listDocuments();
    await client.restore();

    expect(sent.map((s) => [new URL(s.url, "http://x").pathname, s.credentials])).toEqual([
      ["/v1/auth/sign-in", "include"],
      ["/v1/documents", "omit"],
      ["/v1/auth/refresh", "include"],
    ]);
    // The refresh is authorised by the cookie alone; an old token is not sent with it.
    expect(sent[2]?.headers.Authorization).toBeUndefined();
  });
});

describe("a token that ran out", () => {
  it("is replaced by ONE refresh, however many requests found it expired", async () => {
    let fresh = false;
    const { client, sent } = pretend(async (s) => {
      if (s.url.endsWith("/sign-in")) return { status: 200, json: TOKEN("pla_old") };
      if (s.url.endsWith("/refresh")) {
        await new Promise((resolve) => setTimeout(resolve, 5)); // both 401s arrive first
        fresh = true;
        return { status: 200, json: TOKEN("pla_new") };
      }
      return fresh && s.headers.Authorization === "Bearer pla_new" ? { status: 200, json: [] } : NOT_SIGNED_IN;
    });
    await client.signIn("ada@example.org", "a long password");

    const [documents, answers] = await Promise.all([client.listDocuments(), client.listAnswers()]);

    expect(documents).toEqual([]);
    expect(answers).toEqual([]);
    // The service ends the session when a refresh token is used twice: one refresh only.
    expect(sent.filter((s) => s.url.endsWith("/refresh"))).toHaveLength(1);
    expect(sent.filter((s) => s.headers.Authorization === "Bearer pla_new")).toHaveLength(2);
  });

  it("makes ONE request when the page asks twice at start (React does in development)", async () => {
    const { client, sent } = pretend(() => ({ status: 200, json: TOKEN("pla_one") }));
    const [first, second] = await Promise.all([client.restore(), client.restore()]);
    expect(first?.user.email).toBe("ada@example.org");
    expect(second).toBe(first);
    expect(sent).toHaveLength(1);
  });

  it("signs the person out when the refresh is refused too", async () => {
    const { client, sent } = pretend((s) =>
      s.url.endsWith("/sign-in") ? { status: 200, json: TOKEN("pla_old") } : NOT_SIGNED_IN,
    );
    const onSignedOut = vi.fn();
    client.onSignedOut = onSignedOut;
    await client.signIn("ada@example.org", "a long password");

    await expect(client.listDocuments()).rejects.toMatchObject({ status: 401, code: "not_signed_in" });
    expect(onSignedOut).toHaveBeenCalledTimes(1);
    expect(client.isSignedIn).toBe(false);
    // One try, one refresh, and no second try with a token that is known to be dead.
    expect(sent.map((s) => new URL(s.url, "http://x").pathname)).toEqual([
      "/v1/auth/sign-in",
      "/v1/documents",
      "/v1/auth/refresh",
    ]);
  });

  it("says 'no session' at start without calling it an error", async () => {
    const { client } = pretend(() => NOT_SIGNED_IN);
    await expect(client.restore()).resolves.toBeNull();
  });

  it("does NOT call the person signed out when the service cannot be reached", async () => {
    const client = new ApiClient({
      fetch: (() => Promise.reject(new TypeError("Failed to fetch"))) as typeof fetch,
      lock: (work) => work(),
    });
    const onSignedOut = vi.fn();
    client.onSignedOut = onSignedOut;
    await expect(client.restore()).rejects.toMatchObject({ status: 0, code: "unreachable" });
    expect(onSignedOut).not.toHaveBeenCalled();
  });
});

describe("errors", () => {
  it("turns the service's error body into one ApiError", async () => {
    const { client } = pretend(() => ({
      status: 429,
      headers: { "Retry-After": "17", "X-Request-ID": "req-header" },
      json: {
        error: {
          code: "rate_limited",
          message: "Too many requests.",
          details: [{ field: "body.password", problem: "too short" }],
          request_id: "req-42",
        },
      },
    }));
    const error = await client.signIn("ada@example.org", "x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 429,
      code: "rate_limited",
      message: "Too many requests.",
      requestId: "req-42",
      retryAfterS: 17,
      fields: ["body.password: too short"],
    });
  });

  it("copes with an error that is not the service's body (a proxy's page)", async () => {
    const fetchIt = (async () => new Response("<html>Bad Gateway</html>", { status: 502 })) as typeof fetch;
    const client = new ApiClient({ fetch: fetchIt, lock: (work) => work() });
    await expect(client.signIn("a@b.org", "x")).rejects.toMatchObject({ status: 502, code: "http_error" });
  });

  it("returns nothing for a 204 (delete)", async () => {
    const { client, sent } = pretend(() => ({ status: 204 }));
    await expect(client.deleteDocument("d".repeat(32))).resolves.toBeUndefined();
    expect(sent[0]?.method).toBe("DELETE");
    expect(sent[0]?.url).toBe(`/v1/documents/${"d".repeat(32)}`);
  });
});

describe("upload", () => {
  class PretendUpload implements UploadRequest {
    static made: PretendUpload[] = [];
    static answers: { status: number; text: string }[] = [];
    method = "";
    url = "";
    headers: Record<string, string> = {};
    body: Blob | null = null;
    upload: UploadRequest["upload"] = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    status = 0;
    responseText = "";
    constructor() {
      PretendUpload.made.push(this);
    }
    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }
    setRequestHeader(name: string, value: string) {
      this.headers[name] = value;
    }
    getResponseHeader() {
      return null;
    }
    send(body: Blob) {
      this.body = body;
      const answer = PretendUpload.answers.shift();
      if (!answer) throw new Error("no answer scripted for this upload");
      this.upload.onprogress?.({ loaded: 5, total: 10 });
      this.upload.onprogress?.({ loaded: 10, total: 10 });
      this.status = answer.status;
      this.responseText = answer.text;
      queueMicrotask(() => this.onload?.());
    }
  }

  const UPLOADED = { document: { document_id: "d".repeat(32), status: "queued" }, job_id: "j".repeat(32), duplicate: false };

  function uploader(refreshAnswer: Answer) {
    PretendUpload.made = [];
    const { sent } = pretend(() => refreshAnswer);
    const fetchIt = (async (input: RequestInfo | URL, init?: RequestInit) => {
      sent.push({ method: init?.method ?? "GET", url: String(input), headers: {}, body: null, credentials: init?.credentials });
      return new Response(JSON.stringify(refreshAnswer.json), { status: refreshAnswer.status });
    }) as typeof fetch;
    const client = new ApiClient({ fetch: fetchIt, lock: (work) => work(), newUpload: () => new PretendUpload() });
    return { client, sent };
  }

  it("sends the file as the raw body, with its name in the address, and reports progress", async () => {
    const { client } = uploader({ status: 200, json: TOKEN("pla_one") });
    await client.restore();
    PretendUpload.answers = [{ status: 201, text: JSON.stringify(UPLOADED) }];
    const file = new File(["%PDF-1.7 pretend"], "my paper.pdf", { type: "application/pdf" });
    const seen: number[] = [];

    const result = await client.upload(file, (fraction) => seen.push(fraction));

    const request = PretendUpload.made[0];
    expect(result.job_id).toBe("j".repeat(32));
    expect(request?.method).toBe("POST");
    expect(request?.url).toBe("/v1/documents?filename=my+paper.pdf");
    expect(request?.body).toBe(file);
    expect(request?.headers).toMatchObject({ Authorization: "Bearer pla_one", "Content-Type": "application/pdf" });
    expect(seen).toEqual([0.5, 1]);
  });

  it("refreshes once and sends the file again when the token had run out", async () => {
    const { client, sent } = uploader({ status: 200, json: TOKEN("pla_new") });
    PretendUpload.answers = [
      { status: 401, text: JSON.stringify(NOT_SIGNED_IN.json) },
      { status: 201, text: JSON.stringify(UPLOADED) },
    ];
    const result = await client.upload(new File(["x"], "a.txt"), () => undefined);
    expect(result.duplicate).toBe(false);
    expect(sent.filter((s) => s.url.endsWith("/refresh"))).toHaveLength(1);
    expect(PretendUpload.made[1]?.headers.Authorization).toBe("Bearer pla_new");
  });

  it("gives the service's reason when the file is refused", async () => {
    const { client } = uploader({ status: 200, json: TOKEN("pla_one") });
    PretendUpload.answers = [
      { status: 415, text: JSON.stringify({ error: { code: "unsupported_file_type", message: "Not a PDF.", details: [], request_id: "r" } }) },
    ];
    await expect(client.upload(new File(["x"], "a.bin"), () => undefined)).rejects.toMatchObject({
      status: 415,
      code: "unsupported_file_type",
      message: "Not a PDF.",
    });
  });
});

describe("the routes the client calls", () => {
  it("are all in the service's OpenAPI schema, with that method", () => {
    // `tsc` checks the same thing when the project is built; this says it in a test too.
    const paths = schema.paths as Record<string, Record<string, unknown>>;
    for (const [name, [method, path]] of Object.entries(ROUTES)) {
      expect(paths[path]?.[method], `${name}: ${method.toUpperCase()} ${path}`).toBeDefined();
    }
  });
});
