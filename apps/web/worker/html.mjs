/** Rewrites of a rendered page's HTML that do not depend on who asked for it. */

const STYLESHEET_LINK = /<link\b(?=[^>]*rel="stylesheet")[^>]*href="([^"]+\.css)"[^>]*>/g;

const BODY_TAG = /<body\b[^>]*>/;

const stylesheets = new Map();

/** A stylesheet's text, its urls made absolute since it leaves the folder they are relative to. */
function rebase(css, href) {
  const base = new URL(href, "https://assets.local");
  const absolute = css.replace(/url\(\s*(['"]?)([^'")\s]+)\1\s*\)/g, (match, quote, url) => {
    if (/^(data:|https?:|\/\/|#)/.test(url)) return match;
    const resolved = new URL(url, base);
    return `url(${quote}${resolved.pathname}${resolved.search}${quote})`;
  });
  return absolute.replace(/@font-face\s*\{([^}]*)\}/g, (match, body) =>
    body.includes("font-display") ? match : `@font-face{font-display:swap;${body}}`,
  );
}

async function stylesheet(href, env) {
  const known = stylesheets.get(href);
  if (known) return known;
  const asset = await env.ASSETS.fetch(
    new Request(new URL(href, "https://assets.local"), { headers: { "accept-encoding": "identity" } }),
  );
  if (!asset.ok) return undefined;
  const css = rebase(await asset.text(), href);
  stylesheets.set(href, css);
  return css;
}

/**
 * Carry each stylesheet in the page, so a first visit paints without a second round trip. They open
 * the body: link previews (WhatsApp) give up on a head that does not close within 300 KB.
 */
export async function inlineStylesheets(html, env) {
  const hrefs = [...new Set([...html.matchAll(STYLESHEET_LINK)].map(([, href]) => href))];
  const css = new Map(await Promise.all(hrefs.map(async (href) => [href, await stylesheet(href, env)])));
  let styles = "";
  const unlinked = html.replace(STYLESHEET_LINK, (link, href) => {
    if (!css.get(href)) return link;
    styles += `<style data-href="${href}">${css.get(href)}</style>`;
    return "";
  });
  return unlinked.replace(BODY_TAG, (body) => body + styles);
}

/** Drop ARIA references to ids the page does not hold. */
export function repairAria(html) {
  const ids = new Set([...html.matchAll(/\sid="([^"]+)"/g)].map(([, id]) => id));
  return html.replace(/\saria-(describedby|labelledby|controls)="([^"]*)"/g, (_, attribute, value) => {
    const kept = value.split(/\s+/).filter((id) => ids.has(id));
    return kept.length ? ` aria-${attribute}="${kept.join(" ")}"` : "";
  });
}
