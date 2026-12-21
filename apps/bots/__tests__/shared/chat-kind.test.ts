/**
 * The chat kind a message is posted with, through the real GaiaClient with only the
 * axios transport faked: the API words a browser hand-off's ask by it.
 */
import { GaiaClient } from "@gaia/shared/bots";
import { describe, expect, it, vi } from "vitest";
import { createDeliveryFailureReporter } from "../../../../libs/shared/ts/src/bots/delivery-failures";
import { HarnessAdapter } from "../../harness/src/adapter";
import { resolveEmulation } from "../../harness/src/emulation";
import { TranscriptRecorder } from "../../harness/src/transcript";
import { injectGaia } from "./helpers/inject-gaia";

const MESSAGES_PATH = "/api/v1/bot/messages";

/** The bodies the harness posts to the messages endpoint, which refuses each so no follow starts. */
async function postedBodies(channelId?: string): Promise<object[]> {
  const post = vi.fn(async (url: string, _body?: object) => {
    if (url === MESSAGES_PATH) throw new Error("refused");
    return { data: { status: "queued" } };
  });
  const gaia = new GaiaClient("http://gaia.test", "bot-key", "http://web.test");
  (gaia as unknown as { client: unknown }).client = {
    post,
    get: vi.fn(async () => ({ data: {} })),
  };
  const adapter = new HarnessAdapter(
    resolveEmulation("telegram"),
    new TranscriptRecorder("telegram"),
  );
  injectGaia(adapter, gaia, createDeliveryFailureReporter(gaia, "telegram"));
  await adapter.simulateMessage("5550001", "book a table", { channelId });
  return post.mock.calls
    .filter(([url]) => url === MESSAGES_PATH)
    .map(([, body]) => body as object);
}

describe("a posted message", () => {
  it("says it comes from a DM when the user writes to the bot directly", async () => {
    const [body] = await postedBodies();
    expect(body).toMatchObject({ is_dm: true });
  });

  it("says it comes from a group when the user writes in one", async () => {
    const [body] = await postedBodies("-100777");
    expect(body).toMatchObject({ is_dm: false, channel_id: "-100777" });
  });
});
