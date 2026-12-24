import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { RETRY_LIMIT } from "../src/failure";
import gaiaRequest from "./gaia-request.json" with { type: "json" };
import { bundleWorker, Harness } from "./harness";

let worker: Harness;
let keys = 0;
const newKey = () => `email:${++keys}`;

beforeAll(async () => {
  worker = new Harness(await bundleWorker());
});
afterAll(() => worker.dispose());
beforeEach(() => worker.reset());

describe("an accepted email", () => {
  it("reaches Cloudflare exactly as GAIA wrote it", async () => {
    const { id } = await worker.deliver(gaiaRequest, newKey());

    expect((await worker.ended(id)).output).toMatchObject({ outcome: "sent" });
    expect(worker.attempts).toEqual([
      {
        from: { email: "brief@heygaia.io", name: "GAIA" },
        to: ["reader@example.com"],
        subject: gaiaRequest.subject,
        html: gaiaRequest.html,
        replyTo: "aryan@heygaia.io",
        headers: gaiaRequest.headers,
      },
    ]);
    expect(worker.reports).toEqual([]);
  });

  it("needs neither a reply address nor headers", async () => {
    const { sender, to, subject, html } = gaiaRequest;
    const { id } = await worker.deliver(
      { sender, to, subject, html },
      newKey(),
    );

    expect((await worker.ended(id)).status).toBe("complete");
    expect(worker.attempts[0].replyTo).toBeUndefined();
  });
});

describe("the same email asked for again", () => {
  it("is not sent twice after it went out", async () => {
    const key = newKey();
    const first = await worker.deliver(gaiaRequest, key);
    await worker.ended(first.id);

    const second = await worker.deliver(gaiaRequest, key);

    await worker.ended(second.id);
    expect(second).toEqual(first);
    expect(worker.attempts).toHaveLength(1);
  });

  it("is sent once when twenty requests arrive together", async () => {
    const key = newKey();
    const answers = await Promise.all(
      Array.from({ length: 20 }, () => worker.deliver(gaiaRequest, key)),
    );
    await worker.ended(answers[0].id);

    expect(new Set(answers.map(({ id }) => id)).size).toBe(1);
    expect(worker.attempts).toHaveLength(1);
  });

  it("does not join an email with another key", async () => {
    const [one, two] = await Promise.all([
      worker.deliver(gaiaRequest, newKey()),
      worker.deliver(gaiaRequest, newKey()),
    ]);
    await Promise.all([worker.ended(one.id), worker.ended(two.id)]);

    expect(worker.attempts).toHaveLength(2);
  });
});

describe("a refusal that passes with time", () => {
  it.each([
    "E_RATE_LIMIT_EXCEEDED",
    "E_DAILY_LIMIT_EXCEEDED",
    "E_EMAIL_SENDING_NOT_READY",
    "E_INTERNAL_SERVER_ERROR",
  ])("waits out %s and sends without bothering anyone", async (code) => {
    worker.refusals = [code, code, code];
    const { id } = await worker.deliver(gaiaRequest, newKey());

    expect((await worker.ended(id)).output).toMatchObject({ outcome: "sent" });
    expect(worker.attempts).toHaveLength(4);
    expect(worker.reports).toEqual([]);
  });

  it("gives up after its last retry and tells a person", async () => {
    worker.refusals = Array(RETRY_LIMIT + 5).fill("E_DAILY_LIMIT_EXCEEDED");
    const { id } = await worker.deliver(gaiaRequest, newKey());

    expect((await worker.ended(id)).status).toBe("errored");
    expect(worker.attempts).toHaveLength(RETRY_LIMIT + 1);
    expect(worker.reports).toHaveLength(1);
  });
});

describe("a refusal that never passes", () => {
  it.each(["E_ACCOUNT_SUSPENDED", "E_VALIDATION_ERROR", "UNCODED"])(
    "stops at once on %s and tells a person",
    async (code) => {
      worker.refusals = [code];
      const { id } = await worker.deliver(gaiaRequest, newKey());

      expect((await worker.ended(id)).status).toBe("errored");
      expect(worker.attempts).toHaveLength(1);
      expect(worker.reports).toHaveLength(1);
    },
  );

  it("tells GAIA the reason and which delivery, not the person or subject", async () => {
    worker.refusals = ["E_ACCOUNT_SUSPENDED"];
    const { id } = await worker.deliver(gaiaRequest, newKey());
    await worker.ended(id);

    expect(worker.reports).toEqual([
      {
        delivery_id: id,
        code: "E_ACCOUNT_SUSPENDED",
        detail: "Cloudflare refused: E_ACCOUNT_SUSPENDED",
      },
    ]);
  });

  it("still tells a person when GAIA is down at first", async () => {
    worker.refusals = ["E_ACCOUNT_SUSPENDED"];
    worker.reportStatuses = [503, 502, 500];
    const { id } = await worker.deliver(gaiaRequest, newKey());
    await worker.ended(id);

    expect(worker.reports).toHaveLength(1);
    expect(worker.attempts).toHaveLength(1);
  });

  it("keeps its own reason when nobody could be told", async () => {
    worker.refusals = ["E_ACCOUNT_SUSPENDED"];
    worker.reportStatuses = Array(20).fill(503);
    const { id } = await worker.deliver(gaiaRequest, newKey());

    const { status, error } = await worker.ended(id);
    expect(status).toBe("errored");
    expect(error?.message).toContain("E_ACCOUNT_SUSPENDED");
    expect(worker.reports).toEqual([]);
  });

  it("ends quietly for a recipient Cloudflare suppresses", async () => {
    worker.refusals = ["E_RECIPIENT_SUPPRESSED"];
    const { id } = await worker.deliver(gaiaRequest, newKey());

    expect((await worker.ended(id)).output).toMatchObject({
      outcome: "suppressed",
    });
    expect(worker.attempts).toHaveLength(1);
    expect(worker.reports).toEqual([]);
  });
});

describe("a request the Worker refuses", () => {
  it("sends nothing without the right token", async () => {
    for (const token of ["", "wrong", `test-token-and-more`]) {
      const response = await worker.post(gaiaRequest, { key: newKey(), token });
      expect(response.status).toBe(401);
    }
    expect(worker.attempts).toEqual([]);
  });

  it("lets nobody in when it was deployed without its token", async () => {
    const open = new Harness(await bundleWorker(), { token: null });
    for (const token of ["undefined", "null", ""]) {
      const response = await open.post(gaiaRequest, { key: newKey(), token });
      expect(response.status).toBe(401);
    }
    await open.dispose();
  });

  it("asks for an idempotency key", async () => {
    expect((await worker.post(gaiaRequest)).status).toBe(400);
  });

  it.each([
    ["not JSON", "{"],
    ["nobody to send to", { ...gaiaRequest, to: [] }],
    ["no body", { ...gaiaRequest, html: "" }],
    ["a field it does not know", { ...gaiaRequest, bcc: ["x@example.com"] }],
  ])("rejects %s", async (_, body) => {
    expect((await worker.post(body, { key: newKey() })).status).toBe(422);
  });

  it("serves one path and one method", async () => {
    expect((await worker.fetch("/", "POST")).status).toBe(404);
    expect((await worker.fetch("/emails", "GET")).status).toBe(405);
  });
});
