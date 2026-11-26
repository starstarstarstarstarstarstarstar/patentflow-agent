import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ApiClient } from "./api/client";
import { AuthProvider } from "./auth";
import "./styles.css";

// The only setting the page has. It is an ADDRESS, not a secret: everything in a web
// bundle can be read by whoever opens the page, so no key or password may ever be put in
// one. Empty means "the same origin as this page", which is how it runs locally.
const client = new ApiClient({ baseUrl: import.meta.env.VITE_API_BASE ?? "" });

const root = document.getElementById("root");
if (root === null) throw new Error("index.html has no #root element");
createRoot(root).render(
  <StrictMode>
    <AuthProvider client={client}>
      <App />
    </AuthProvider>
  </StrictMode>,
);
