"use client";

import { useParams, usePathname } from "next/navigation";
import type { MouseEvent } from "react";
import {
  buildChatPathname,
  extractConversationIdFromPath,
  isChatPathname,
} from "./currentConversationId";

/**
 * Active chat id from the URL, synced with App Router navigations
 * (`router.push` / `<Link>`), client-side `history.pushState`/`replaceState`
 * switches on `/c`, and browser back/forward (`popstate`) via Next.js's
 * built-in `usePathname()` integration.
 */
export function useActiveChatRouteId(): string | undefined {
  const pathname = usePathname();
  const params = useParams<{ id?: string }>();
  if (isChatPathname(pathname)) {
    return extractConversationIdFromPath(pathname);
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
  }
  return true;
}
