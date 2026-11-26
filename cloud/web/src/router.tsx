// A very small router: the address bar is the state.
//
// The app has five screens, so a routing library would be more code to learn than this
// file is to read. It uses real paths (/documents/abc), not "#" addresses, so a page can
// be reloaded or linked to; the server has to answer every path with index.html for that
// (Vite's dev and preview servers do).
import { type MouseEvent, type ReactNode, useSyncExternalStore } from "react";

const CHANGED = "prooflayer:navigate";

function subscribe(onChange: () => void): () => void {
  window.addEventListener("popstate", onChange); // the browser's back and forward buttons
  window.addEventListener(CHANGED, onChange); // our own navigate()
  return () => {
    window.removeEventListener("popstate", onChange);
    window.removeEventListener(CHANGED, onChange);
  };
}

export function navigate(to: string, options: { replace?: boolean } = {}): void {
  if (options.replace) window.history.replaceState(null, "", to);
  else window.history.pushState(null, "", to);
  window.dispatchEvent(new Event(CHANGED));
}

/** The current path and query, for example "/answers/abc?job=def". */
export function useLocation(): { path: string; query: URLSearchParams } {
  const href = useSyncExternalStore(
    subscribe,
    () => window.location.pathname + window.location.search,
  );
  const [path = "/", search = ""] = href.split("?");
  return { path, query: new URLSearchParams(search) };
}

export function Link(props: { to: string; children: ReactNode; className?: string }) {
  function onClick(event: MouseEvent<HTMLAnchorElement>) {
    // Ctrl-click, middle click and the like must still open a new tab: leave them alone.
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(props.to);
  }
  return (
    <a href={props.to} onClick={onClick} className={props.className}>
      {props.children}
    </a>
  );
}
