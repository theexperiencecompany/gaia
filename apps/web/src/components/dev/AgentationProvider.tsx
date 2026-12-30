"use client";

import { useSyncExternalStore } from "react";
import { clientLazy } from "@/lib/clientLazy";

// `agentation` is a devDependency; `clientLazy` keeps it out of production
// builds and defers dev compilation until a non-Electron browser mounts it.
const Agentation =
  process.env.NODE_ENV === "development"
    ? clientLazy(() =>
        import("agentation").then((m) => ({ default: m.Agentation })),
      )
    : null;

const AGENTATION_ENDPOINT =
  process.env.NEXT_PUBLIC_AGENTATION_ENDPOINT ?? "http://localhost:4747";

const noopUnsubscribe = () => {
  /* static browser identity never changes */
};
const emptySubscribe = () => noopUnsubscribe;
const getServerSnapshot = () => false;
// The annotation overlay is for a person in a browser: it covers controls in
// the Electron shell, and in e2e it swallowed the agent's taps.
const getClientSnapshot = () =>
  !navigator.userAgent.includes("Electron") && !navigator.webdriver;

export function AgentationProvider() {
  const shouldRender = useSyncExternalStore(
    emptySubscribe,
    getClientSnapshot,
    getServerSnapshot,
  );
  if (!Agentation || !shouldRender) return null;
  return <Agentation endpoint={AGENTATION_ENDPOINT} />;
}
