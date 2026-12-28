/**
 * Which transport an outbound attachment URL is fetched with.
 *
 * Step screenshots used to be R2 objects, so every attachment URL was public and
 * the SSRF-guarded public fetch was the only path. The API can now serve them
 * itself at `GET /api/v1/browser/shots/{code}/{index}.png` on GAIA's own base URL, which in
 * development is a loopback address the guard correctly refuses — so the photo
 * silently became a text caption. A URL on our own origin therefore goes through
 * the authenticated client, and everything else keeps the guard.
 *
 * Only axios and the public fetch are faked; the origin decision, `GaiaClient`
 * and `BaseBotAdapter.fetchOutboundArtifact` under test are all real.
 */

import {
  BaseBotAdapter,
  type ConversationSurface,
  type OutboundFile,
  type PlatformName,
  renderForPlatform,
} from "@gaia/shared/bots";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OutboundAttachment } from "../../../../../libs/shared/ts/src/bots/adapter/outbound-delivery.types";
import { GaiaClient } from "../../../../../libs/shared/ts/src/bots/api";
import type { FollowSurface } from "../../../../../libs/shared/ts/src/bots/conversation/follower.types";
import { fetchPublicAsset } from "../../../../../libs/shared/ts/src/bots/utils/public-fetch";
import { RETRY_POLICY } from "../../../../../libs/shared/ts/src/retry";

const API_BASE = "https://api.gaia.test";
const DESTINATION_ID = "123456789";
const PNG = Buffer.from("fake-png-bytes");

const axiosGet = vi.fn();

vi.mock("../../../../../libs/shared/ts/src/bots/utils/public-fetch", () => ({
  fetchPublicAsset: vi.fn(),
  assertIsPublicHttpsUrl: vi.fn(),
  isNonPublicAddress: vi.fn(() => false),
}));
const publicFetch = vi.mocked(fetchPublicAsset);

/** Concrete adapter that keeps the file the base class fetched and handed it. */
class TestAdapter extends BaseBotAdapter {
  readonly platform: PlatformName = "discord";
  protected readonly defaultServerPort = 3200;

  protected async initialize(): Promise<void> {
    /* no platform client under test */
  }
  protected async registerCommands(): Promise<void> {
    /* no commands under test */
  }
  protected async registerEvents(): Promise<void> {
    /* no events under test */
  }
  protected async start(): Promise<void> {
    /* nothing to connect */
  }
  protected async stop(): Promise<void> {
    /* nothing to disconnect */
  }
  protected async resumeSurface(): Promise<ConversationSurface> {
    throw new Error("no restart under test");
  }
  protected async deliverOutbound(): Promise<void> {
    /* no outbound delivery under test */
  }
  sentFile: OutboundFile | null = null;
  /** Errors the platform throws on the next uploads, one per attempt. */
  uploadFailures: unknown[] = [];
  protected async sendOutboundFile(
    _destinationId: string,
    file: OutboundFile,
  ): Promise<void> {
    const failure = this.uploadFailures.shift();
    if (failure !== undefined) throw failure;
    this.sentFile = file;
  }
  /** Whether the platform takes the next photo by its URL, as Telegram does a public one. */
  takesPhotoByUrl = false;
  photosByUrl: string[] = [];
  captionsByUrl: string[] = [];
  protected override async sendPhotoFromUrl(
    _destinationId: string,
    url: string,
    caption: string,
  ): Promise<boolean> {
    if (this.takesPhotoByUrl) {
      this.photosByUrl.push(url);
      this.captionsByUrl.push(caption);
    }
    return this.takesPhotoByUrl;
  }
  override buildContext() {
    return {} as never;
  }

  install(gaia: GaiaClient): void {
    (this as unknown as { gaia: GaiaClient }).gaia = gaia;
    (this as unknown as { analytics: unknown }).analytics = {
      capture: vi.fn(),
      alias: vi.fn(),
    };
  }

  async fetch(attachment: OutboundAttachment): Promise<OutboundFile | null> {
    await this.deliverOutboundFile(DESTINATION_ID, attachment, false);
    return this.sentFile;
  }

  /** Sends a reply's session artifact the way a follow does, through the adapter's real follow surface. */
  sendFollowFile(path: string, shortUrl?: string): Promise<void> {
    const surface = (
      this as unknown as {
        followSurface: (
          surface: ConversationSurface,
          conversationId: string,
          platformUserId: string,
          channelId: string | null,
        ) => FollowSurface;
      }
    ).followSurface({} as ConversationSurface, "conv-1", DESTINATION_ID, null);
    return surface.sendFile("conv-1", {
      path,
      content_type: "application/pdf",
      opens_at: "https://app.gaia.test/c/conv-1",
      short_url: shortUrl,
    });
  }

  /** Sends a notice's image the way a follow does, through the adapter's real follow surface. */
  sendFollowPhoto(
    url: string,
    caption = "Two GitHub threads are on you",
  ): Promise<void> {
    const surface = (
      this as unknown as {
        followSurface: (
          surface: ConversationSurface,
          conversationId: string,
          platformUserId: string,
          channelId: string | null,
        ) => FollowSurface;
      }
    ).followSurface({} as ConversationSurface, "conv-1", DESTINATION_ID, null);
    return surface.sendPhoto(url, caption);
  }
}

/**
 * A real `GaiaClient` on a real axios instance — so `baseURL` is whatever the
 * constructor actually stored — with only the network call replaced.
 */
/** The same adapter on Telegram, whose messages render as HTML. */
class TelegramTestAdapter extends TestAdapter {
  override readonly platform: PlatformName = "telegram";
}

function setup(baseUrl = API_BASE, Adapter = TestAdapter) {
  const gaia = new GaiaClient(baseUrl, "bot-key", "https://app.gaia.test");
  (gaia as unknown as { client: { get: typeof axiosGet } }).client.get =
    axiosGet;
  const adapter = new Adapter();
  adapter.install(gaia);
  return adapter;
}

function attachment(url: string): OutboundAttachment {
  return { filename: "step-1.png", url };
}

describe("fetchOutboundArtifact URL routing", () => {
  beforeEach(() => {
    axiosGet.mockReset();
    axiosGet.mockResolvedValue({
      data: new Uint8Array(PNG).buffer,
      headers: { "content-type": "image/png" },
    });
    publicFetch.mockReset();
    publicFetch.mockResolvedValue({ data: PNG, contentType: "image/png" });
  });

  it("fetches a URL on GAIA's own API through the authenticated client", async () => {
    const adapter = setup();

    const artifact = await adapter.fetch(
      attachment(`${API_BASE}/shots/c0de/1.png`),
    );

    expect(publicFetch).not.toHaveBeenCalled();
    expect(axiosGet).toHaveBeenCalledTimes(1);
    const [, options] = axiosGet.mock.calls[0];
    expect(options.responseType).toBe("arraybuffer");
    expect(options.headers["X-Bot-API-Key"]).toBe("bot-key");
    expect(options.headers["X-Bot-Platform"]).toBe("discord");
    expect(options.headers["X-Bot-Platform-User-Id"]).toBe(DESTINATION_ID);
    // Same 100 MB transport cap as every other binary download, so the
    // per-platform OUTBOUND_FILE_LIMITS note still does the user-facing work.
    expect(options.maxContentLength).toBe(100 * 1024 * 1024);
    expect(options.maxBodyLength).toBe(100 * 1024 * 1024);
    expect(artifact?.mime).toBe("image/png");
    expect(artifact?.data.toString()).toBe(PNG.toString());
  });

  it.each([
    ["a trailing slash on the configured base", `${API_BASE}/`],
    ["an uppercase host", "https://API.GAIA.TEST"],
    ["the default port spelled out", "https://api.gaia.test:443"],
  ])("still matches its own origin with %s", async (_label, baseUrl) => {
    const adapter = setup(baseUrl);

    await adapter.fetch(attachment(`${API_BASE}/shots/c0de/1.png`));

    expect(publicFetch).not.toHaveBeenCalled();
    expect(axiosGet).toHaveBeenCalledTimes(1);
  });

  it("fetches a plain-http screenshot on a dev/self-hosted API through the authenticated client", async () => {
    // The guard is https-only, so a loopback API's own screenshot has to take
    // the authenticated path or it cannot be downloaded at all.
    const adapter = setup("http://localhost:8121/api/v1");

    const artifact = await adapter.fetch(
      attachment("http://localhost:8121/shots/c0de/1.png"),
    );

    expect(publicFetch).not.toHaveBeenCalled();
    expect(axiosGet).toHaveBeenCalledTimes(1);
    expect(artifact?.data.toString()).toBe(PNG.toString());
  });

  it("keeps the SSRF-guarded public fetch for another origin", async () => {
    const adapter = setup();
    const url = "https://cdn.example.com/browser_steps/s/1.png";

    await adapter.fetch(attachment(url));

    expect(axiosGet).not.toHaveBeenCalled();
    expect(publicFetch).toHaveBeenCalledTimes(1);
    expect(publicFetch.mock.calls[0][0]).toBe(url);
  });

  it.each([
    [
      "our host as a suffixed domain",
      "https://api.gaia.test.evil.com/shots/c/1.png",
    ],
    ["our host in the path", "https://evil.com/api.gaia.test/shots/c/1.png"],
    [
      "our host in the query",
      "https://evil.com/shots/c/1.png?x=https://api.gaia.test",
    ],
    ["our host as a userinfo", "https://api.gaia.test@evil.com/shots/c/1.png"],
    ["a different port", "https://api.gaia.test:8443/shots/c/1.png"],
    ["a different scheme", "http://api.gaia.test/shots/c/1.png"],
  ])(
    "treats %s as external, so the guard still applies",
    async (_label, url) => {
      const adapter = setup();

      await adapter.fetch(attachment(url));

      expect(axiosGet).not.toHaveBeenCalled();
      expect(publicFetch).toHaveBeenCalledTimes(1);
      expect(publicFetch.mock.calls[0][0]).toBe(url);
    },
  );
});

describe("a follow's file the API cannot serve", () => {
  const unavailable = { response: { status: 503 } };
  const rateLimited = Object.assign(new Error("Too Many Requests"), {
    error_code: 429,
    parameters: { retry_after: 1 },
  });

  beforeEach(() => {
    vi.useFakeTimers();
    axiosGet.mockReset();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("gives up fetching once the OWN_API retries are spent, so the follow can link the file instead", async () => {
    axiosGet.mockRejectedValue(unavailable);
    const adapter = setup();

    const sent = adapter.sendFollowFile("report.pdf");
    const settled = sent.then(
      () => "delivered",
      (error: unknown) => error,
    );
    await vi.advanceTimersByTimeAsync(5 * 60_000);

    await expect(
      Promise.race([settled, Promise.resolve("still retrying")]),
    ).resolves.toMatchObject({ status: 503 });
    expect(axiosGet).toHaveBeenCalledTimes(RETRY_POLICY.OWN_API.retries + 1);
    expect(adapter.sentFile).toBeNull();
  });

  it("captions a reply's file with the short link its writing tool attached", async () => {
    // Regression: the runtime merge sent bot file messages without their heygaia.link.
    axiosGet.mockResolvedValue({
      data: new Uint8Array(PNG).buffer,
      headers: { "content-type": "application/pdf" },
    });
    const adapter = setup();

    await adapter.sendFollowFile("report.pdf", "https://heygaia.link/ab12cd");

    expect(adapter.sentFile?.caption).toBe("https://heygaia.link/ab12cd");
  });

  it("fetches once and keeps retrying the upload while the platform rate-limits it", async () => {
    axiosGet.mockResolvedValue({
      data: new Uint8Array(PNG).buffer,
      headers: { "content-type": "application/pdf" },
    });
    const adapter = setup();
    adapter.uploadFailures = [rateLimited, rateLimited, rateLimited];

    const sent = adapter.sendFollowFile("report.pdf");
    // Each retry waits the platform's retry_after, then the PLATFORM_SEND backoff.
    await vi.advanceTimersByTimeAsync(30_000);
    await sent;

    expect(axiosGet).toHaveBeenCalledTimes(1);
    expect(adapter.sentFile?.filename).toBe("report.pdf");
  });
});

describe("the file name a notice's image arrives under", () => {
  beforeEach(() => {
    axiosGet.mockReset();
    axiosGet.mockResolvedValue({
      data: new Uint8Array(PNG).buffer,
      headers: { "content-type": "image/jpeg" },
    });
  });

  it("names a brief's edition by its type, not by the signed URL's last segment", async () => {
    // Regression: Telegram showed a tall brief as a download named "jpg?t=<token>",
    // and with no image extension it never rendered a preview.
    const adapter = setup();

    await adapter.sendFollowPhoto(
      `${API_BASE}/briefings/editions/k1/jpg?t=WyJrMSIsImpwZyJd`,
    );

    expect(adapter.sentFile?.filename).toBe("image.jpg");
  });

  it("keeps a URL's own file name when it has an extension", async () => {
    const adapter = setup();

    await adapter.sendFollowPhoto(`${API_BASE}/shots/c0de/step-3.png?sig=x`);

    expect(adapter.sentFile?.filename).toBe("step-3.png");
  });
});

describe("a photo the platform fetches by its URL", () => {
  const SHOT = `${API_BASE}/shots/c0de/step-3.jpg`;

  beforeEach(() => {
    axiosGet.mockReset();
    axiosGet.mockResolvedValue({
      data: new Uint8Array(PNG).buffer,
      headers: { "content-type": "image/jpeg" },
    });
  });

  it("is never downloaded or uploaded by the bot", async () => {
    const adapter = setup();
    adapter.takesPhotoByUrl = true;

    await adapter.sendFollowPhoto(SHOT);

    expect(adapter.photosByUrl).toEqual([SHOT]);
    expect(axiosGet).not.toHaveBeenCalled();
    expect(adapter.sentFile).toBeNull();
  });

  it("goes as bytes when the platform will not take it by URL", async () => {
    const adapter = setup();

    await adapter.sendFollowPhoto(SHOT);

    expect(adapter.sentFile?.filename).toBe("step-3.jpg");
  });

  it("carries its caption rendered like a message, links and bold included", async () => {
    // Regression: a brief's caption reached Telegram as raw [review the invoices](https://…).
    const caption =
      "**Two bills** are due: [review the invoices](https://heygaia.link/i)";
    const adapter = setup(API_BASE, TelegramTestAdapter);
    adapter.takesPhotoByUrl = true;

    await adapter.sendFollowPhoto(SHOT, caption);

    expect(adapter.captionsByUrl).toEqual([
      renderForPlatform(caption, "telegram"),
    ]);
    expect(adapter.captionsByUrl[0]).toContain(
      '<a href="https://heygaia.link/i">review the invoices</a>',
    );
  });

  it("carries its caption rendered when it goes as bytes", async () => {
    const caption = "[review the invoices](https://heygaia.link/i)";
    const adapter = setup(API_BASE, TelegramTestAdapter);

    await adapter.sendFollowPhoto(SHOT, caption);

    expect(adapter.sentFile?.caption).toBe(
      renderForPlatform(caption, "telegram"),
    );
  });
});
