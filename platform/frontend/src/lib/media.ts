/** Subscriptions to user/OS preferences (theme, reduced motion) for components that draw. */
import { useMemo, useSyncExternalStore } from "react";

function subscribeMedia(query: string) {
  return (callback: () => void) => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function")
      return () => undefined;
    const list = window.matchMedia(query);
    list.addEventListener("change", callback);
    return () => {
      list.removeEventListener("change", callback);
    };
  };
}

function matches(query: string): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(query).matches
  );
}

const REDUCED = "(prefers-reduced-motion: reduce)";
const DARK = "(prefers-color-scheme: dark)";

const subscribeReduced = subscribeMedia(REDUCED);

export function usePrefersReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeReduced,
    () => matches(REDUCED),
    () => false,
  );
}

function subscribeTheme(callback: () => void) {
  const unsubscribeMedia = subscribeMedia(DARK)(callback);
  window.addEventListener("aifp:theme", callback);
  const observer = new MutationObserver(callback);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => {
    unsubscribeMedia();
    window.removeEventListener("aifp:theme", callback);
    observer.disconnect();
  };
}

/** The theme actually shown: the explicit choice, else the OS preference. */
export function resolvedTheme(): "light" | "dark" {
  const attr = document.documentElement.getAttribute("data-theme");
  if (attr === "light" || attr === "dark") return attr;
  return matches(DARK) ? "dark" : "light";
}

export function useResolvedTheme(): "light" | "dark" {
  return useSyncExternalStore(subscribeTheme, resolvedTheme, () => "light");
}

export function useMediaQuery(query: string): boolean {
  const subscribe = useMemo(() => subscribeMedia(query), [query]);
  return useSyncExternalStore(
    subscribe,
    () => matches(query),
    () => false,
  );
}
