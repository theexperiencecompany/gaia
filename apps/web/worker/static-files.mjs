/**
 * The files a build names by their content. A deploy ships only its own, so a tab opened before it would ask for
 * chunks that are gone; `deploy.sh keep-web-static` keeps every build's files in a bucket, which prunes them after 30 days.
 */

const IMMUTABLE = "public, max-age=31536000, immutable";

/** GAIA's player and animation, packed at build time far tighter than the edge packs a file as it sends it. */
export const TIGHTLY_PACKED = [
  { file: /\/player\.[^/]+\.wasm$/, type: "application/wasm" },
  // Only for a page that asks for it (config/urls.ts): one from before this unpacks what it gets itself.
  { file: /\/gaia\.riv\.[^/]+\.gz$/, type: "application/x-rive", asks: "unpacked" },
];
export const PACKED_SUFFIX = ".br";

/** The tightly packed copy of a file that has one. Cloudflare undoes the packing for a browser that cannot. */
async function packedCopy(request, env) {
  const url = new URL(request.url);
  const packed = TIGHTLY_PACKED.find(({ file }) => file.test(url.pathname));
  if (!packed || (packed.asks && !url.searchParams.has(packed.asks))) return undefined;
  url.pathname += PACKED_SUFFIX;
  const copy = await env.ASSETS.fetch(new Request(url, { method: request.method }));
  if (copy.status !== 200) return undefined;
  const headers = {
    "content-type": packed.type,
    "content-encoding": "br",
    // Without no-transform the edge may unpack it and pack it again, looser.
    "cache-control": `${IMMUTABLE}, no-transform`,
  };
  return new Response(copy.body, { headers, encodeBody: "manual" });
}

export async function serveStaticFile(request, env) {
  const packed = await packedCopy(request, env);
  if (packed) return packed;
  const current = await env.ASSETS.fetch(request);
  if (current.status !== 404) return current;
  const kept = await env.WEB_STATIC_R2_BUCKET.get(new URL(request.url).pathname.slice(1));
  if (!kept) return current;
  const headers = new Headers({ etag: kept.httpEtag });
  kept.writeHttpMetadata(headers);
  headers.set("cache-control", IMMUTABLE);
  return new Response(kept.body, { headers });
}
