// The frame of the app with a pretend service: which screen shows, and what moving between
// the two sign-in forms must NOT carry over.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "./App";
import { ApiClient } from "./api/client";
import { AuthProvider } from "./auth";

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

const REFUSED = { error: { code: "invalid_credentials", message: "The email or the password is wrong.", details: [], request_id: "r1" } };
const NO_SESSION = { error: { code: "not_signed_in", message: "Sign in to use this route.", details: [], request_id: "r0" } };

function start() {
  const fetchIt = (async (input: RequestInfo | URL) =>
    new Response(JSON.stringify(String(input).endsWith("/refresh") ? NO_SESSION : REFUSED), { status: 401 })) as typeof fetch;
  const client = new ApiClient({ fetch: fetchIt, lock: (work) => work() });
  render(
    <AuthProvider client={client}>
      <App />
    </AuthProvider>,
  );
}

describe("the app without a session", () => {
  it("shows the sign-in form at any address", async () => {
    window.history.replaceState(null, "", "/documents");
    start();
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(window.location.pathname).toBe("/sign-in");
    // Nothing of the signed-in app is on the page: no navigation, no sign-out button.
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("does not carry a refused sign-in over to the form that creates an account", async () => {
    start();
    await screen.findByRole("heading", { name: "Sign in" });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ada@example.org" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "not the password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The email or the password is wrong.");

    fireEvent.click(screen.getByRole("link", { name: "Create one" }));
    await screen.findByRole("heading", { name: "Create an account" });

    // The old error was about ANOTHER form. Under the new heading it read "The account was
    // not created. The email or the password is wrong.", which is false: nothing was tried.
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    // And a password typed for one purpose is not left in a form with another purpose.
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
  });
});
