import type { Browser } from "@e2e-dev/web";
import { expect } from "e2e";

/**
 * The built worker's pages must hydrate, not only render: a client chunk that
 * throws or fails to load still ships a 200 with the right title.
 */
const STATIC_ASSETS = "/_next/static/";

/** Static requests the browser itself saw fail; the page's error events cannot see a CSS or lazy chunk fetch. */
const routeFailures = new WeakMap<Browser, string[]>();

/** Records every uncaught error, every static asset that did not load, and every CSP violation. */
function recordBreakage({ staticPrefix }: { staticPrefix: string }) {
  const problems: string[] = [];
  (window as unknown as { __breakage: string[] }).__breakage = problems;

  // Capture phase, because a failed <script>, <link> or <img> reports its error
  // on the element and does not bubble.
  window.addEventListener(
    "error",
    (event: Event) => {
      if (event instanceof ErrorEvent) {
        problems.push(`uncaught: ${event.message}`);
        return;
      }
      const target = event.target as Element | null;
      const url = target?.getAttribute("src") ?? target?.getAttribute("href");
      if (!url) return;
      const resolved = new URL(url, location.href);
      if (!resolved.pathname.startsWith(staticPrefix)) return;
      problems.push(`failed: ${resolved.href}`);
    },
    true,
  );

  // Report-only violations fire this event too, so the worker's CSP is proven before it enforces.
  document.addEventListener("securitypolicyviolation", (event) => {
    problems.push(`csp: ${event.effectiveDirective} ${event.blockedURI}`);
  });
}

/** Only the worker under test answers: the API, analytics and fonts stay offline. */
export async function stayOnWorker(
  browser: Browser,
  baseUrl: string,
): Promise<void> {
  const origin = new URL(baseUrl).origin;
  const foreign = origin.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const failures: string[] = [];
  routeFailures.set(browser, failures);
  // Read every static asset through the route so a 404 or a dropped chunk is
  // recorded even when no element fires an error event.
  await browser.route("**/_next/static/**", async (route) => {
    try {
      const response = await route.fetch();
      if (response.status < 200 || response.status >= 300) {
        failures.push(`failed: ${response.url} (${response.status})`);
      }
      await route.fulfill({
        status: response.status,
        headers: response.headers,
        body: await response.body(),
      });
    } catch {
      failures.push(`failed: ${route.request.url}`);
      await route.continue();
    }
  });
  await browser.route(new RegExp(`^(?!${foreign}(/|$))`), (route) =>
    route.abort(),
  );
}

/** Collect every uncaught error, every static asset that did not load, and every CSP violation. */
export async function watchForBreakage(
  browser: Browser,
  baseUrl: string,
): Promise<void> {
  await stayOnWorker(browser, baseUrl);
  await browser.addInitScript(recordBreakage, { staticPrefix: STATIC_ASSETS });
}

export async function breakage(browser: Browser): Promise<string[]> {
  const page = await browser.evaluate(
    () => (window as unknown as { __breakage?: string[] }).__breakage ?? [],
  );
  return [...(routeFailures.get(browser) ?? []), ...page];
}

/** Runs in the page: every class on an element, and the selector of every style rule loaded. */
export function collectRenderedStyles() {
  const classes = new Set<string>();
  for (const element of document.querySelectorAll("[class]")) {
    for (const name of element.classList) classes.add(name);
  }
  const selectors: string[] = [];
  interface CssRuleList {
    [index: number]: CssRule;
    length: number;
  }
  interface CssRule {
    type?: number;
    selectorText?: string;
    cssRules?: CssRuleList;
  }
  const walk = (rules: CssRuleList) => {
    for (let index = 0; index < rules.length; index++) {
      const rule = rules[index];
      if (typeof rule.selectorText === "string")
        selectors.push(rule.selectorText);
      if (rule.cssRules) walk(rule.cssRules);
    }
  };
  for (const sheet of Array.from(document.styleSheets)) {
    // Another origin's sheet is unreadable from the page and holds none of the build's utilities.
    if (sheet.href && new URL(sheet.href).origin !== location.origin) continue;
    walk(sheet.cssRules as unknown as CssRuleList);
  }
  return { classes: [...classes], selectors };
}

/** The page paints its first classed element, and its initial document has finished loading. */
export async function waitForStyledContent(browser: Browser): Promise<void> {
  await browser.locator("body [class]").first().waitFor({ state: "attached" });
  await expect
    .poll(() => browser.evaluate(() => document.readyState))
    .toBe("complete");
  // `complete` can precede a lazy chunk or a late stylesheet; wait for the
  // site's own resource count to stay quiet through one poll interval. Another
  // origin's requests (favicons, analytics) never settle in CI and hold no build CSS.
  let last = -1;
  await expect
    .poll(
      async () => {
        const count = await browser.evaluate(
          () =>
            performance
              .getEntriesByType("resource")
              .filter((entry) => new URL(entry.name).origin === location.origin)
              .length,
        );
        const settled = count === last;
        last = count;
        return settled;
      },
      { timeout: 5_000, intervals: [500] },
    )
    .toBe(true);
}
