/** The brand page's "Download all" archive holds exactly the files the page offers one by one. */
import { execFileSync } from "node:child_process";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  BRAND_ASSET_GROUPS,
  BRAND_ASSETS_ZIP,
} from "@/features/landing/data/brandContent";

const PUBLIC_DIR = path.join(process.cwd(), "public");

describe("brand assets archive", () => {
  it("contains every downloadable brand file and nothing else", () => {
    const listed = execFileSync("unzip", [
      "-Z1",
      path.join(PUBLIC_DIR, BRAND_ASSETS_ZIP),
    ])
      .toString()
      .trim()
      .split("\n")
      .sort();
    const offered = [
      ...new Set(
        BRAND_ASSET_GROUPS.flatMap((group) =>
          group.assets.flatMap((asset) =>
            asset.downloadOptions.map((option) => path.basename(option.path)),
          ),
        ),
      ),
    ].sort();
    expect(listed).toEqual(offered);
  });
});
