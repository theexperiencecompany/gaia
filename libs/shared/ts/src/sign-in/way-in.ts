/**
 * The first thing the card shows, as HTML. A server sends it with the page, so it is there before
 * any script is; door.ts then takes it over. It must stay free of imports a server cannot run.
 */

import type { ServerHost } from "./host.types";

const GOOGLE_LOGO = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="#4285F4" d="M23.5 12.27c0-.85-.08-1.67-.22-2.45H12v4.64h6.45a5.52 5.52 0 0 1-2.39 3.62v3h3.87c2.26-2.09 3.57-5.16 3.57-8.81z"/><path fill="#34A853" d="M12 24c3.24 0 5.96-1.07 7.93-2.92l-3.87-3c-1.07.72-2.44 1.15-4.06 1.15-3.13 0-5.78-2.11-6.72-4.95h-4v3.1A12 12 0 0 0 12 24z"/><path fill="#FBBC05" d="M5.28 14.28a7.2 7.2 0 0 1 0-4.56v-3.1h-4a12 12 0 0 0 0 10.76l4-3.1z"/><path fill="#EA4335" d="M12 4.77c1.77 0 3.35.61 4.6 1.8l3.42-3.42A11.5 11.5 0 0 0 12 0 12 12 0 0 0 1.28 6.62l4 3.1C6.22 6.88 8.87 4.77 12 4.77z"/></svg>`;
const ARROW = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`;
const LINE = "Work, life, all of it. I’ll get it done.";

/** Where something on the card leads: a page, or whatever the app around it does. */
export type Way = { href: string } | { act: () => void };

export interface Ways {
  /** Done by the app, Google opens in another window, and the card says what it waits for. */
  google: Way;
  terms: Way;
  privacy: Way;
  /** A quiet way out, under the window. */
  aside: { label: string } & ({ href: string } | { server: ServerHost });
}

/** One field and its button. The button starts disabled: without a script it only reloads the page. */
export function formHtml(field: string, label: string): string {
  return `<form novalidate><input ${field}><button aria-label="${label}" disabled>${ARROW}</button></form>`;
}

export function escaped(text: string): string {
  return text.replace(/[&<>"]/g, (mark) => `&#${mark.charCodeAt(0)};`);
}

function way(
  name: keyof Ways,
  className: string,
  html: string,
  to: Ways[keyof Ways],
  attributes = "",
): string {
  const common = `class="${className}" data-way="${name}"`;
  return "href" in to
    ? `<a ${common} href="${escaped(to.href)}"${attributes}>${html}</a>`
    : `<button type="button" ${common}>${html}</button>`;
}

export function wayInHtml(ways: Ways, line = LINE): string {
  const elsewhere = ' target="_blank" rel="noopener"';
  const google = way(
    "google",
    "main",
    `${GOOGLE_LOGO}Continue with Google`,
    ways.google,
  );
  const terms = way("terms", "to-page", "Terms", ways.terms, elsewhere);
  const privacy = way(
    "privacy",
    "to-page",
    "Privacy Policy",
    ways.privacy,
    elsewhere,
  );
  const email = formHtml(
    `type="email" placeholder="or your email" autocomplete="email" spellcheck="false" aria-label="Your email"`,
    "Continue",
  );
  return `<h1>Hand me anything</h1><p role="status">${escaped(line)}</p><div class="door">${google}${email}<div class="terms">By continuing you agree to the ${terms} and ${privacy}</div></div>${way("aside", "own", escaped(ways.aside.label), ways.aside)}`;
}
