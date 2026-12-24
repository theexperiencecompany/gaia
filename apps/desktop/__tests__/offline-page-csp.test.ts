/** The offline page's policy names its inline style and script by hash: an edit without a new hash leaves the page unstyled and "Try again" dead. */

import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const page = readFileSync(join(__dirname, "../resources/offline.html"), "utf8");

function inlineHash(tag: "style" | "script"): string {
  const body = page.split(`<${tag}>`)[1].split(`</${tag}>`)[0];
  return createHash("sha256").update(body).digest("base64");
}

describe("offline page content security policy", () => {
  it.each(["style", "script"] as const)("allows its own inline %s", (tag) => {
    expect(page).toContain(`${tag}-src 'sha256-${inlineHash(tag)}'`);
  });

  it("allows no other inline code", () => {
    expect(page).not.toContain("unsafe-inline");
  });
});
