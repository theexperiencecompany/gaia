import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET as integrationCard } from "./integration/route";
import { GET as useCaseCard } from "./use-case/route";

const API = "https://api.test/api/v1";

vi.mock("@/lib/serverApiBaseUrl", () => ({ getServerApiBaseUrl: () => API }));
vi.mock("./card", () => ({
  cardResponse: async () => new Response("card"),
  loadAppIcon: async () => null,
}));

const ROUTES = [
  {
    route: "integration",
    GET: integrationCard,
    prefix: "/integrations/public/",
  },
  { route: "use-case", GET: useCaseCard, prefix: "/workflows/public/" },
];

const fetchMock = vi.fn(
  async (_url: string) => new Response("{}", { status: 404 }),
);

function cardRequest(route: string, slug: string): NextRequest {
  const url = new URL(`https://site.test/api/og/${route}`);
  url.searchParams.set("slug", slug);
  return new NextRequest(url);
}

/** The addresses asked for, as a server resolves them. */
const fetchedUrls = () =>
  fetchMock.mock.calls.map(([url]) => new URL(url).href);

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockClear();
});

describe.each(ROUTES)("the $route card's slug", ({ route, GET, prefix }) => {
  it("names one record, whatever characters it holds", async () => {
    await GET(cardRequest(route, "../../user/me?full=1#x"));

    expect(fetchedUrls()).toContain(
      `${API}${prefix}..%2F..%2Fuser%2Fme%3Ffull%3D1%23x`,
    );
  });

  it.each([".", ".."])("is refused when it is %s", async (slug) => {
    const response = await GET(cardRequest(route, slug));

    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
