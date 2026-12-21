/**
 * Rule (bots_shared.split_within_limit): a long reply is split into chunks that each fit the
 * platform's limit once rendered, losing and duplicating nothing, even through code fences and
 * wide tables.
 *
 * Covers libs/shared/ts/src/bots/utils/text.ts:409 (chunkResponse). A chunk over the limit is
 * refused by the platform and the user gets no reply; a lost or repeated piece garbles the
 * answer. Losslessness is checked by joining the chunks and removing whitespace and backticks
 * (a cut inside a fence closes and reopens it, which only adds those) and comparing with the
 * original the same way.
 *
 * Mutant (confirmed to fail): `limit - FENCE_HEADROOM` -> `limit` for cutLimit at text.ts:419
 * (a chunk of a fenced block grows past the limit once the fence is closed).
 *
 * Bounds: three texts a little past their platform's limit (prose and a fenced block on
 * discord, a table on telegram through its real markdown renderer); each checked once, in any
 * order.
 */
import type { PlatformName } from "../../../libs/shared/ts/src/bots/types";
import { PLATFORM_MARKDOWN } from "../../../libs/shared/ts/src/bots/utils/formatters";
import {
  chunkResponse,
  PLATFORM_LIMITS,
} from "../../../libs/shared/ts/src/bots/utils/text";

type Case = "prose" | "fence" | "table";

const CASES: Record<
  Case,
  { text: string; platform: PlatformName; render?: (chunk: string) => string }
> = {
  prose: {
    text: "Lorem ipsum dolor sit amet. ".repeat(75),
    platform: "discord",
  },
  fence: {
    text: `\`\`\`\n${"code line here\n".repeat(150)}\`\`\``,
    platform: "discord",
  },
  table: {
    text: `| name | value |\n| --- | --- |\n${"| row | 1234 |\n".repeat(280)}`,
    platform: "telegram",
    render: PLATFORM_MARKDOWN.telegram,
  },
};

const bare = (text: string) => text.replace(/[\s`]/g, "");

let overLimit = 0;
let lossy = 0;

export const chunkIt = (which: Case) => {
  const { text, platform, render } = CASES[which];
  const chunks = chunkResponse(text, platform, render);
  const measure = (chunk: string) => (render ? render(chunk) : chunk).length;
  if (chunks.some((chunk) => measure(chunk) > PLATFORM_LIMITS[platform]))
    overLimit += 1;
  if (bare(chunks.join("")) !== bare(text)) lossy += 1;
};

export const everyChunkFits = () => overLimit === 0;
export const nothingLostOrRepeated = () => lossy === 0;
