/**
 * Ties a browser sign-in's `gaia://` callback to the sign-in this app started.
 *
 * Any page can open a `gaia://auth/callback?token=` link, so a token alone would let it sign
 * the app into an account of its choosing. The API hands the nonce back beside the token.
 *
 * @module sign-in-nonce
 */

import { randomUUID } from "node:crypto";
import type { paths } from "@gaia/shared/api/generated";

const DESKTOP_SIGN_IN_PATH =
  "/api/v1/oauth/login/workos/desktop" satisfies keyof paths;

/** One per sign-in tab opened: the user may open two and finish either. */
const pending = new Set<string>();

/** The link to open: a desktop sign-in gains a nonce to answer with, any other is unchanged. */
export function startSignIn(link: string): string {
  if (!URL.canParse(link)) return link;
  const url = new URL(link);
  if (url.pathname !== DESKTOP_SIGN_IN_PATH) return link;
  const nonce = randomUUID();
  pending.add(nonce);
  url.searchParams.set("nonce", nonce);
  return url.href;
}

/** Whether a callback answers a sign-in this app started. True once, which ends every pending one. */
export function finishSignIn(nonce: string | null): boolean {
  if (nonce === null || !pending.has(nonce)) return false;
  pending.clear();
  return true;
}
