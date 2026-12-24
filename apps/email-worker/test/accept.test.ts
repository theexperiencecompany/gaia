/** Accepting an email when Cloudflare refuses a used id, which the local engine never does. */
import { describe, expect, it, vi } from "vitest";
import type { Env } from "../src/env";
import worker from "../src/index";
import gaiaRequest from "./gaia-request.json" with { type: "json" };

vi.mock("../src/delivery", () => ({ EmailDelivery: class {} }));

const TOKEN = "test-token"; // pragma: allowlist secret

function envWith(deliveries: { create: unknown; get: unknown }): Env {
  return { EMAIL_WORKER_TOKEN: TOKEN, DELIVERIES: deliveries } as never as Env;
}

const post = (env: Env) =>
  worker.fetch(
    new Request("https://email-worker/emails", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${TOKEN}`,
        "Idempotency-Key": "support-email:GAIA-1:user",
      },
      body: JSON.stringify(gaiaRequest),
    }),
    env,
  );

describe("starting a delivery", () => {
  it("names it so Cloudflare takes the id, and keeps it past the API's retries", async () => {
    const create = vi.fn().mockResolvedValue({});
    const response = await post(envWith({ create, get: vi.fn() }));

    expect(response.status).toBe(202);
    const [{ id, retention }] = create.mock.calls[0];
    expect(id).toMatch(/^[a-f0-9]{64}$/);
    expect(await response.json()).toEqual({ id });
    expect(retention).toEqual({
      successRetention: "3 days",
      errorRetention: "14 days",
    });
  });

  it("accepts a repeat of an email that already has one", async () => {
    const create = vi
      .fn()
      .mockRejectedValue(new Error("(instance.already_exists) in use"));
    const get = vi.fn().mockResolvedValue({});

    expect((await post(envWith({ create, get }))).status).toBe(202);
  });

  it("never claims an email it could not store", async () => {
    const create = vi.fn().mockRejectedValue(new Error("workflows are down"));
    const get = vi.fn().mockRejectedValue(new Error("instance.not_found"));

    await expect(post(envWith({ create, get }))).rejects.toThrow(
      "workflows are down",
    );
  });
});
