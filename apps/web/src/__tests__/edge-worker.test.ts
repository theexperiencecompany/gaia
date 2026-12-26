/** The Worker in front of the app, in workerd: what the edge may cache, and what is added to a page after the cache. */
import { execFileSync } from "node:child_process";
import { once } from "node:events";
import {
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { type IncomingMessage, request } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { buffer } from "node:stream/consumers";
import { brotliCompressSync } from "node:zlib";
import { Miniflare } from "miniflare";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { deployProps } from "../../worker/deploy-key.mjs";

const SITE_POLICY = "default-src 'self'; script-src 'self' 'unsafe-inline'";
const PROXY_POLICY = "frame-ancestors 'self'";
const UNLISTED_SCRIPT = "https://unlisted.example/payload.js";
const EDGE_CACHE_CONTROL = "cloudflare-cdn-cache-control";
const STYLESHEET = "/_next/static/chunks/site.css";

const APP_PATH_ROUTES = {
  "/[locale]/(landing)/pricing/page": "/[locale]/pricing",
  "/[locale]/(landing)/compare/[slug]/page": "/[locale]/compare/[slug]",
  "/[locale]/(landing)/[guide]/page": "/[locale]/[guide]",
  "/[locale]/(main)/c/page": "/[locale]/c",
  "/[locale]/(main)/c/[id]/page": "/[locale]/c/[id]",
  "/[locale]/(sign-in)/login/page": "/[locale]/login",
  "/api/public-pages/revalidate/route": "/api/public-pages/revalidate",
};
const PRERENDER_MANIFEST = {
  routes: {
    "/en/pricing": { srcRoute: "/[locale]/pricing" },
    "/en/c": { srcRoute: "/[locale]/c" },
    "/en/ai-email-assistant": { srcRoute: "/[locale]/[guide]" },
  },
  dynamicRoutes: { "/[locale]/compare/[slug]": {} },
};

// Stands in for OpenNext's worker: it echoes what reached the app, and answers each route as Next would.
const BASE_WORKER = `
const PAGE = '<html><head><link rel="stylesheet" href="${STYLESHEET}"/><script>self.inline = 1</script><script src="${UNLISTED_SCRIPT}"></script></head><body class="site"><main></main></body></html>';
export default {
  async fetch(request) {
    const { pathname } = new URL(request.url);
    if (pathname === "/api/public-pages/revalidate")
      return Response.json({ revalidated: [{ route: "/[locale]/(landing)/marketplace/[slug]", type: "page" }] });
    const headers = new Headers({
      "content-type": "text/html; charset=utf-8",
      "x-app-cookie": request.headers.get("cookie") ?? "",
      "x-app-language": request.headers.get("accept-language") ?? "",
      "x-app-conditional": request.headers.get("if-none-match") ?? "",
    });
    if (pathname === "/mcp-sandbox-proxy.html") headers.set("content-security-policy", ${JSON.stringify(PROXY_POLICY)});
    else headers.set("content-security-policy-report-only", ${JSON.stringify(SITE_POLICY)});
    if (pathname === "/login" || pathname.startsWith("/c/")) headers.set("cache-control", "private, no-store");
    else headers.set("cache-control", "public, s-maxage=60, stale-while-revalidate=86400");
    if (pathname === "/compare/stale") headers.set("x-opennext-cache", "STALE");
    if (pathname === "/compare/gone") return new Response("gone", { status: 404, headers });
    if (pathname.startsWith("/compare/")) headers.append("set-cookie", "NEXT_LOCALE=en; Path=/; HttpOnly");
    return new Response(PAGE, { headers });
  },
};
`;

/** The slice of the R2 binding the test seeds; miniflare's own type for it does not resolve here. */
interface StaticBucket {
  put(
    key: string,
    value: string,
    options: { httpMetadata: { contentType: string } },
  ): Promise<unknown>;
}

const TIGHTLY_PACKED = brotliCompressSync("tightly packed");
const PLAYER = "/_next/static/media/player.1a2b.wasm";
const ANIMATION = "/_next/static/media/gaia.riv.1a2b.gz";
/** A build from before the packed copies has none. */
const UNPACKED_PLAYER = "/_next/static/media/player.old1.wasm";

function asset(url: string): Response {
  const { pathname } = new URL(url);
  if (pathname === `${PLAYER}.br` || pathname === `${ANIMATION}.br`)
    return new Response(TIGHTLY_PACKED);
  if (pathname.includes("/old-") || pathname.endsWith(".br"))
    return new Response("not found", { status: 404 });
  return new Response("body{color:red}");
}

let workDir: string;
const workers: Record<string, Miniflare> = {};

beforeAll(() => {
  workDir = mkdtempSync(path.join(tmpdir(), "edge-worker-"));
  const openNext = path.join(workDir, ".open-next");
  mkdirSync(openNext);
  mkdirSync(path.join(workDir, ".next"));
  writeFileSync(path.join(openNext, "worker.js"), BASE_WORKER);
  writeFileSync(path.join(workDir, ".next/BUILD_ID"), "build-1");
  writeFileSync(
    path.join(workDir, ".next/app-path-routes-manifest.json"),
    JSON.stringify(APP_PATH_ROUTES),
  );
  writeFileSync(
    path.join(workDir, ".next/prerender-manifest.json"),
    JSON.stringify(PRERENDER_MANIFEST),
  );
  execFileSync(
    process.execPath,
    [path.join(process.cwd(), "scripts/wrap-edge-worker.mjs")],
    { cwd: workDir },
  );
  const files = [
    "worker.js",
    ...readdirSync(openNext).filter((file) => file !== "worker.js"),
  ];
  for (const mode of ["enforce", "report-only"]) {
    workers[mode] = new Miniflare({
      compatibilityDate: "2026-02-24",
      modulesRoot: openNext,
      modules: files.map((file) => ({
        type: "ESModule" as const,
        path: path.join(openNext, file),
        contents: readFileSync(path.join(openNext, file), "utf8"),
      })),
      bindings: { CSP_MODE: mode, GAIA_LINK_HOST: "links.test" },
      serviceBindings: {
        ASSETS: ({ url }: { url: string }) => asset(url) as never,
      },
      r2Buckets: ["WEB_STATIC_R2_BUCKET"],
    });
  }
});

afterAll(async () => {
  await Promise.all(Object.values(workers).map((worker) => worker.dispose()));
  rmSync(workDir, { recursive: true, force: true });
});

const get = (pathname: string, headers: Record<string, string> = {}) =>
  workers.enforce.dispatchFetch(`http://localhost${pathname}`, { headers });

describe("edge worker CSP", () => {
  it.each(["enforce", "report-only"])(
    "keeps the sandbox proxy's enforced frame-ancestors untouched under CSP_MODE=%s",
    async (mode) => {
      const response = await workers[mode].dispatchFetch(
        "http://localhost/mcp-sandbox-proxy.html",
      );
      const html = await response.text();

      expect(response.headers.get("content-security-policy")).toBe(
        PROXY_POLICY,
      );
      expect(response.headers.has("content-security-policy-report-only")).toBe(
        false,
      );
      expect(html).not.toContain("nonce=");
    },
  );

  it.each(["/pricing", "/login"])(
    "nonces the inline script of %s but not an unlisted external script",
    async (pathname) => {
      const response = await get(pathname);
      const html = await response.text();
      const nonce = response.headers
        .get("content-security-policy")
        ?.match(/'nonce-([^']+)'/)?.[1];

      expect(nonce).toBeTruthy();
      expect(html).toContain(
        `<script nonce="${nonce}">self.inline = 1</script>`,
      );
      expect(html).toContain(`<script src="${UNLISTED_SCRIPT}"></script>`);
    },
  );

  it("never lets a browser revalidate into a 304, whose body holds the old nonce", async () => {
    const response = await get("/pricing", { "if-none-match": '"old"' });
    expect(response.headers.get("x-app-conditional")).toBe("");
  });
});

describe("edge caching", () => {
  it.each(["/pricing", "/fr/pricing", "/c", "/ai-email-assistant"])(
    "lets the edge hold the prerendered %s and serve it stale while it refreshes",
    async (pathname) => {
      const { headers } = await get(pathname);
      expect(headers.get(EDGE_CACHE_CONTROL)).toBe(
        "public, max-age=600, stale-while-revalidate=86400",
      );
      // s-maxage would switch stale-while-revalidate off at the edge.
      expect(headers.get("cache-control")).toBe(
        "public, max-age=0, must-revalidate",
      );
    },
  );

  it.each(["/login", "/c/some-chat", "/compare/gone"])(
    "leaves %s to the app's own headers",
    async (pathname) => {
      expect((await get(pathname)).headers.has(EDGE_CACHE_CONTROL)).toBe(false);
    },
  );

  it("renders a page anew for a hard refresh", async () => {
    const { headers } = await get("/pricing", { "cache-control": "no-cache" });
    expect(headers.has(EDGE_CACHE_CONTROL)).toBe(false);
  });

  it("never holds a share link, whose path looks like a page's", async () => {
    const response = await workers.enforce.dispatchFetch(
      "http://links.test/ai-email-assistant",
    );
    expect(response.headers.has(EDGE_CACHE_CONTROL)).toBe(false);
  });

  it("asks again at once for a page the app is already rebuilding", async () => {
    const { headers } = await get("/compare/stale");
    expect(headers.get(EDGE_CACHE_CONTROL)).toMatch(/^public, max-age=1,/);
  });

  it("purges the pages a revalidation names, without failing it", async () => {
    const response = await workers.enforce.dispatchFetch(
      "http://localhost/api/public-pages/revalidate",
      { method: "POST" },
    );
    expect(response.status).toBe(200);
  });
});

describe("what a cached page depends on", () => {
  it("shows the app no cookie or language on a page that reads the same for everyone", async () => {
    const { headers } = await get("/pricing", {
      cookie: "NEXT_LOCALE=fr; session=secret",
      "accept-language": "fr-FR",
    });
    expect(headers.get("x-app-cookie")).toBe("");
    expect(headers.get("x-app-language")).toBe("en");
  });

  it("passes only the language on to a translated page", async () => {
    const { headers } = await get("/compare/notion", {
      cookie: "session=secret; NEXT_LOCALE=fr",
      "accept-language": "fr-FR,en;q=0.5",
    });
    expect(headers.get("x-app-cookie")).toBe("NEXT_LOCALE=fr");
    expect(headers.get("x-app-language")).toBe("fr-FR,en;q=0.5");
  });

  it("leaves a page the app renders per request its cookies", async () => {
    const { headers } = await get("/login", { cookie: "session=secret" });
    expect(headers.get("x-app-cookie")).toBe("session=secret");
  });

  it.each([
    ["a visit", {}],
    ["a hard refresh", { "cache-control": "no-cache" }],
  ])(
    "gives the language cookie only to a visitor without it, on %s",
    async (_what, headers) => {
      const first = await get("/compare/notion", headers);
      const again = await get("/compare/notion", {
        ...headers,
        cookie: "NEXT_LOCALE=en",
      });

      expect(first.headers.get("set-cookie")).toMatch(/^NEXT_LOCALE=en;/);
      expect(again.headers.has("set-cookie")).toBe(false);
    },
  );
});

// The local runtime has no Workers Cache, so these pin the key a copy is stored under.
describe("a deploy", () => {
  const PAGE = { app: false };
  const APP_PAGE = { app: true };
  const keyOf = (route: { app: boolean }, buildId: string, headers = {}) =>
    deployProps(new Request("https://site.test/", { headers }), route, buildId);

  it("keeps the cached marketing pages", () => {
    expect(keyOf(PAGE, "new")).toEqual(keyOf(PAGE, "old"));
  });

  it.each([
    ["the app's pages", APP_PAGE, {}],
    ["Next's navigation data", PAGE, { rsc: "1" }],
  ])("starts %s afresh", (_what, route, headers) => {
    expect(keyOf(route, "new", headers)).not.toEqual(
      keyOf(route, "old", headers),
    );
  });
});

describe("files of an earlier build", () => {
  it("still reach a tab opened before the deploy", async () => {
    const kept = (await workers.enforce.getR2Bucket(
      "WEB_STATIC_R2_BUCKET",
    )) as unknown as StaticBucket;
    await kept.put("_next/static/chunks/old-kept.js", "self.old = 1", {
      httpMetadata: { contentType: "text/javascript" },
    });

    const response = await get("/_next/static/chunks/old-kept.js");

    expect(await response.text()).toBe("self.old = 1");
    expect(response.headers.get("content-type")).toBe("text/javascript");
    expect(response.headers.get("cache-control")).toBe(
      "public, max-age=31536000, immutable",
    );
  });

  it("answer 404 once no build that recent had them", async () => {
    const response = await get("/_next/static/chunks/old-pruned.js");
    expect(response.status).toBe(404);
  });
});

describe("GAIA's player and animation", () => {
  /** What goes over the wire: dispatchFetch would already have unpacked it. */
  async function sent(pathname: string, encodings: string) {
    const address = new URL(pathname, await workers.enforce.ready);
    const [response] = (await once(
      request(address, { headers: { "accept-encoding": encodings } }).end(),
      "response",
    )) as [IncomingMessage];
    return { headers: response.headers, body: await buffer(response) };
  }

  it.each([
    [PLAYER, "application/wasm"],
    [`${ANIMATION}?unpacked`, "application/x-rive"],
  ])("sends %s as it was packed at build time", async (pathname, type) => {
    const { headers, body } = await sent(pathname, "br, gzip");

    expect(headers["content-encoding"]).toBe("br");
    expect(headers["content-type"]).toBe(type);
    expect(headers["cache-control"]).toBe(
      "public, max-age=31536000, immutable, no-transform",
    );
    expect(body).toEqual(TIGHTLY_PACKED);
  });

  it("unpacks it for a browser that cannot", async () => {
    const { headers, body } = await sent(PLAYER, "identity");

    expect(headers["content-encoding"]).toBeUndefined();
    expect(body.toString()).toBe("tightly packed");
  });

  it.each([
    ["a build that has no packed copy", UNPACKED_PLAYER],
    ["a page from before it could ask", ANIMATION],
  ])("sends the file itself to %s", async (_who, pathname) => {
    const response = await get(pathname);

    expect(await response.text()).toBe("body{color:red}");
  });
});

describe("stylesheets", () => {
  // Link previews give up on a head that does not close within 300 KB of the page.
  it("travels inside a marketing page, past the head its share tags are in", async () => {
    const html = await (await get("/pricing")).text();
    expect(html).toContain(
      `<body class="site"><style data-href="${STYLESHEET}">body{color:red}`,
    );
    expect(html).not.toContain('rel="stylesheet"');
  });

  it("stays a cacheable file for the signed-in app", async () => {
    const html = await (await get("/c")).text();
    expect(html).toContain(`<link rel="stylesheet" href="${STYLESHEET}"/>`);
  });
});
