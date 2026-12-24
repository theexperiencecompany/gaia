import { EmailAdapterError, EmailRouteError } from "@opencoredev/email-sdk";
import { describe, expect, it } from "vitest";
import { classifyFailure, RETRY_LIMIT, retryDelayMs } from "../src/failure";

const HOUR_MS = 3_600_000;

/** A refusal as the SDK hands it over: under a route error, under an adapter error. */
const refusal = (code?: string, message = "refused") =>
  new EmailRouteError([
    new EmailAdapterError("cloudflare failed", {
      adapter: "cloudflare",
      cause: Object.assign(new Error(message), code ? { code } : {}),
    }),
  ]);

describe("classifyFailure", () => {
  it.each([
    "E_RATE_LIMIT_EXCEEDED",
    "E_DAILY_LIMIT_EXCEEDED",
    "E_EMAIL_SENDING_NOT_READY",
    "E_INTERNAL_SERVER_ERROR",
  ])("tries %s again later", (code) => {
    expect(classifyFailure(refusal(code)).outcome).toBe("try-later");
  });

  it.each([
    "E_VALIDATION_ERROR",
    "E_SENDER_NOT_VERIFIED",
    "E_ACCOUNT_SUSPENDED",
    "E_DELIVERY_FAILED",
    "E_A_CODE_CLOUDFLARE_ADDS_LATER",
  ])("stops on %s", (code) => {
    expect(classifyFailure(refusal(code)).outcome).toBe("failed");
  });

  it("stops when nothing says whether the email went out", () => {
    expect(classifyFailure(refusal(undefined, "connection lost"))).toEqual({
      outcome: "failed",
      detail: "unknown: connection lost",
    });
    expect(classifyFailure("not an error").outcome).toBe("failed");
  });

  it("tells a suppressed recipient apart from a failure", () => {
    expect(classifyFailure(refusal("E_RECIPIENT_SUPPRESSED")).outcome).toBe(
      "suppressed",
    );
  });

  it("gives Cloudflare's own reason, without the address in it", () => {
    const error = refusal(
      "E_DELIVERY_FAILED",
      "550 <asha@example.com> unknown",
    );
    expect(classifyFailure(error).detail).toBe(
      "E_DELIVERY_FAILED: 550 <[address]> unknown",
    );
  });
});

describe("retryDelayMs", () => {
  it("doubles from 30 seconds and never passes an hour", () => {
    expect([1, 2, 3, 7, 8, 31].map(retryDelayMs)).toEqual([
      30_000,
      60_000,
      120_000,
      1_920_000,
      HOUR_MS,
      HOUR_MS,
    ]);
  });

  it("outlasts a daily limit that has just been spent", () => {
    const total = Array.from({ length: RETRY_LIMIT }, (_, i) =>
      retryDelayMs(i + 1),
    ).reduce((sum, delay) => sum + delay, 0);
    expect(total).toBeGreaterThan(24 * HOUR_MS);
    expect(total).toBeLessThan(26 * HOUR_MS);
  });
});
