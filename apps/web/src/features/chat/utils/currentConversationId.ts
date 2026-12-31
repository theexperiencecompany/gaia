const CHAT_PATH_PREFIX_RE =
  /^(\/[a-z]{2}(?:-[A-Za-z]{2})?)?\/c(?:\/([^/?#]+))?(?:\/?(?:[?#].*)?)$/;
const SAFE_CONVERSATION_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

/** Extract a safe conversation id from `/c/<id>` or `/<locale>/c/<id>`, or undefined. */
export function extractConversationIdFromPath(
  pathname: string | null | undefined,
): string | undefined {
  if (!pathname) return undefined;
  const match = CHAT_PATH_PREFIX_RE.exec(pathname);
  const id = match?.[2];
  return id && SAFE_CONVERSATION_ID_RE.test(id) ? id : undefined;
}

/** True when pathname is `/c`, `/c/<id>`, or their locale-prefixed equivalents. */
export function isChatPathname(pathname: string | null | undefined): boolean {
  if (!pathname) return false;
  return CHAT_PATH_PREFIX_RE.test(pathname);
}

/** Build `/c` or `/c/<id>` preserving any locale prefix on `currentPathname`. */
export function buildChatPathname(
  currentPathname: string,
  conversationId: string | null,
): string {
  const localePrefix = CHAT_PATH_PREFIX_RE.exec(currentPathname)?.[1] ?? "";
  return conversationId
    ? `${localePrefix}/c/${conversationId}`
    : `${localePrefix}/c`;
}

/**
 * The conversation id the browser is currently on, or undefined for a new chat.
 * Reads `window.location.pathname` directly so `pushState`/`replaceState` updates
 * are always reflected immediately without waiting for Next's param snapshot.
 */
export function currentConversationId(): string | undefined {
  if (globalThis.window === undefined) return undefined;
  return extractConversationIdFromPath(globalThis.window.location.pathname);
}
