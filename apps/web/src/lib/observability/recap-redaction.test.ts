import type { CaptureResult } from "posthog-js";
import { describe, expect, it } from "vitest";

import { redactRecapCode } from "./recap-redaction";

const SECRET = "k3Xy9-secretCode";

const event = (properties: Record<string, unknown>): CaptureResult =>
  ({ uuid: "u1", event: "$pageview", properties }) as CaptureResult;

describe("redactRecapCode", () => {
  it("strips the code from every URL property of a recap visit", () => {
    const sent = redactRecapCode(
      event({
        $current_url: `https://heygaia.io/recap/${SECRET}?x=1`,
        $pathname: `/recap/${SECRET}`,
        $initial_current_url: `https://heygaia.io/recap/${SECRET}`,
        $session_entry_url: `https://heygaia.io/recap/${SECRET}#top`,
        $browser: "Chrome",
      }),
    );

    expect(JSON.stringify(sent)).not.toContain(SECRET);
    expect(sent?.properties.$current_url).toBe(
      "https://heygaia.io/recap/redacted?x=1",
    );
    expect(sent?.properties.$pathname).toBe("/recap/redacted");
    expect(sent?.properties.$browser).toBe("Chrome");
  });

  it("strips the code from the page hrefs inside a replay snapshot", () => {
    const sent = redactRecapCode(
      event({
        $current_url: `https://heygaia.io/recap/${SECRET}`,
        $snapshot_data: [
          { type: 4, data: { href: `https://heygaia.io/recap/${SECRET}` } },
        ],
      }),
    );

    expect(JSON.stringify(sent)).not.toContain(SECRET);
  });

  it("passes an event from any other page through untouched", () => {
    const original = event({
      $current_url: "https://heygaia.io/dashboard",
      $pathname: "/dashboard",
    });

    expect(redactRecapCode(original)).toBe(original);
  });

  it("passes a dropped event on as dropped", () => {
    expect(redactRecapCode(null)).toBeNull();
  });
});
