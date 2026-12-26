import { test } from "@e2e-dev/web";
import { expect } from "e2e";

/**
 * WhatsApp showed no preview picture for a shared link: the homepage's share tags began 463 KB in.
 * Meta's limits: developers.facebook.com/documentation/business-messaging/whatsapp/link-previews
 */
const MAX_HEAD_BYTES = 300_000;
const MAX_PICTURE_BYTES = 600_000;
const SHARE_TAGS = ["og:title", "og:description", "og:url", "og:image"];
/** The static picture, and a drawn card. */
const PAGES = ["/", "/pricing", "/blog"];

const served = (path: string) =>
  fetch(new URL(path, process.env.SMOKE_BASE_URL));

for (const page of PAGES) {
  test(`${page} can be previewed when its link is shared`, async () => {
    const html = await (await served(page)).text();
    const head = html.slice(0, html.indexOf("</head>") + "</head>".length);
    expect(Buffer.byteLength(head)).toBeLessThan(MAX_HEAD_BYTES);

    const tags = new Map(
      [...head.matchAll(/<meta property="(og:[a-z]+)" content="([^"]+)"/g)].map(
        ([, name, content]) => [name, content.replaceAll("&amp;", "&")],
      ),
    );
    expect(SHARE_TAGS.filter((name) => !tags.has(name))).toEqual([]);

    // The tag names the live site; the bytes to weigh are this build's.
    const picture = new URL(tags.get("og:image") ?? "");
    const response = await served(picture.pathname + picture.search);
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toContain("image/");
    expect((await response.arrayBuffer()).byteLength).toBeLessThan(
      MAX_PICTURE_BYTES,
    );
  });
}
