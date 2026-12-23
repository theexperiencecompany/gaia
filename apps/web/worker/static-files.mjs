/**
 * The files a build names by their content. A deploy ships only its own, so a tab opened before it would ask for
 * chunks that are gone; `deploy.sh keep-web-static` keeps every build's files in a bucket, which prunes them after 30 days.
 */

const IMMUTABLE = "public, max-age=31536000, immutable";

export async function serveStaticFile(request, env) {
  const current = await env.ASSETS.fetch(request);
  if (current.status !== 404) return current;
  const kept = await env.WEB_STATIC_R2_BUCKET.get(new URL(request.url).pathname.slice(1));
  if (!kept) return current;
  const headers = new Headers({ etag: kept.httpEtag });
  kept.writeHttpMetadata(headers);
  headers.set("cache-control", IMMUTABLE);
  return new Response(kept.body, { headers });
}
