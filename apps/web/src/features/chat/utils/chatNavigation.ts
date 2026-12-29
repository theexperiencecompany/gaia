"use client";

import { useParams } from "next/navigation";
import { type MouseEvent, useSyncExternalStore } from "react";
import {
  buildChatPathname,
  extractConversationIdFromPath,
  isChatPathname,
} from "./currentConversationId";

const listeners = new Set<() => void>();

function notifyChatRouteChange(): void {
  for (const listener of listeners) listener();
}

function subscribeChatRoute(listener: () => void): () => void {
  listeners.add(listener);
  if (typeof window !== "undefined") {
    window.addEventListener("popstate", listener);
  }
  return () => {
    listeners.delete(listener);
    if (typeof window !== "undefined") {
      window.removeEventListener("popstate", listener);
    }
  };
}

function getClientChatPathname(): string | null {
  return typeof window === "undefined" ? null : window.location.pathname;
}

function getServerChatPathname(): string | null {
  return null;
}

/**
 * Active chat id from the URL, synced with both App Router navigations and
 * client-side `history.pushState`/`replaceState` switches on `/c`.
 */
export function useActiveChatRouteId(): string | undefined {
  const params = useParams<{ id?: string }>();
  const clientPathname = useSyncExternalStore(
    subscribeChatRoute,
    getClientChatPathname,
    getServerChatPathname,
  );
  if (isChatPathname(clientPathname)) {
    return extractConversationIdFromPath(clientPathname);
  }
  return params?.id;
}

/**
 * Switch between `/c` and `/c/<id>` purely client-side via `history.pushState`
 * when already inside the shared `/c` layout, skipping Next's server `_rsc` fetch.
 */
export function handleClientChatLinkClick(
  event: MouseEvent<HTMLElement>,
  conversationId: string | null,
): boolean {
  if (
    event.defaultPrevented ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey ||
    typeof window === "undefined"
  ) {
    return false;
  }

  const currentPathname = window.location.pathname;
  if (!isChatPathname(currentPathname)) {
    return false;
  }

  event.preventDefault();
  const nextPath = buildChatPathname(currentPathname, conversationId);
  if (currentPathname !== nextPath || window.location.search) {
    window.history.pushState(null, "", nextPath);
    notifyChatRouteChange();
  }
  return true;
}
