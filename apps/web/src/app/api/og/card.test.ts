import { afterEach, describe, expect, it, vi } from "vitest";
import { loadAppIcon } from "./card";

const BASE_URL = "https://site.test";

function stubFetch() {
  const fetchMock = vi.fn(
    async (_url: string) =>
      new Response("png", { headers: { "content-type": "image/png" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("loadAppIcon", () => {
  it.each(["outlook", "jira", "dropbox", "calendly", "calcom", "agentmail"])(
    "fetches %s's icon from the site it lives on",
    async (id) => {
      const fetchMock = stubFetch();

      expect(await loadAppIcon(BASE_URL, id)).not.toBeNull();
      expect(new URL(fetchMock.mock.calls[0][0]).host).toMatch(
        /(google|gstatic)\.com$/,
      );
    },
  );

  it("leaves the icon out when another site does not answer, and still draws the card", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("", { status: 404 })),
    );

    expect(await loadAppIcon(BASE_URL, "outlook")).toBeNull();
  });
});
