/**
 * Rule (bots_telegram.urls_keep_underscores): underscores in URLs and snake_case words are never
 * turned into italics, so a link with a token keeps working.
 *
 * Covers libs/shared/ts/src/bots/utils/formatters.ts:262 (convertToTelegramHtml), which every
 * Telegram reply passes through. A shipped bug italicised the "_x_" runs of a masked sign-in
 * link's token and dropped its underscores, so the link 404ed. The check is that each
 * underscore-bearing token survives byte for byte and no italic tag appears for it.
 *
 * Mutant (confirmed to fail): drop the `(?<!\w)` and `(?!\w)` guards of the `_x_` italic rule at
 * formatters.ts:303 (a token's `_x_` run becomes italics and loses its underscores).
 *
 * Bounds: four tokens, three ways to write them (bare, in a masked link, in prose between
 * words), checked once each, in any order.
 */
import { convertToTelegramHtml } from "../../../libs/shared/ts/src/bots/utils/formatters";

type Token =
  | "https://heygaia.io/auth?token=AjJD_TFC2_1Fgn"
  | "https://example.com/path/some_file_name?a=b_c_d"
  | "user_id"
  | "a_b_c_d";
type Writing = "bare" | "link" | "prose";

let broken = 0;

export const send = (token: Token, writing: Writing) => {
  const text =
    writing === "bare"
      ? token
      : writing === "link"
        ? `[Sign in](${token})`
        : `see the ${token} field and _this_ is emphasis`;
  const html = convertToTelegramHtml(text);
  const italicAroundToken =
    html.includes(`<i>${token}`) || html.includes(`${token}</i>`);
  const urlWithoutItalics = !token.startsWith("http") || !html.includes("<i>");
  if (
    !html.includes(token) ||
    italicAroundToken ||
    (writing !== "prose" && !urlWithoutItalics)
  )
    broken += 1;
};

export const underscoreTokensSurvive = () => broken === 0;
