/** Every page inherits the root metadata, so authors there credit people on pages they never wrote (a /live link preview showed a founder's name). */
import { describe, expect, it, vi } from "vitest";

import { generateMetadata } from "@/app/[locale]/layout";

vi.mock("@/app/fonts", () => ({
  defaultFont: { className: "" },
  getAllFontVariables: () => "",
}));

describe("root layout metadata", () => {
  it("names no authors, so pages without their own inherit none", async () => {
    const metadata = await generateMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    expect(metadata.authors).toBeUndefined();
  });
});
