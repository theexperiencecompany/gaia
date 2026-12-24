import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { INTEGRATION_LOGO_FILES } from "../icons/integration-logos";
import { heldLogoPath } from "./heldLogos";

const ART = new URL("../../../assets/mascot/", import.meta.url).pathname;
const LOGOS = new URL(
  "../../../../../apps/web/public/images/icons/",
  import.meta.url,
).pathname;
const files = [...new Set(Object.values(INTEGRATION_LOGO_FILES))].sort();

it("has every app's logo drawn for GAIA's hands, from the logo as it is now", () => {
  const drawnFrom = JSON.parse(
    readFileSync(`${ART}apps/sources.json`, "utf8"),
  ) as Record<string, string>;
  const now = Object.fromEntries(
    files.map((file) => [
      file,
      createHash("sha256")
        .update(readFileSync(`${LOGOS}${file}`))
        .digest("hex"),
    ]),
  );
  // Out of date: run `pnpm --filter ./apps/web render-held-logos`.
  expect(drawnFrom).toEqual(now);
  expect(
    files.filter(
      (file) => !existsSync(`${ART}${heldLogoPath(`/images/icons/${file}`)}`),
    ),
  ).toEqual([]);
});

it("leaves a logo from somewhere else as it is", () => {
  expect(heldLogoPath("https://example.com/logo.png")).toBeNull();
});
