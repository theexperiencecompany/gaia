import { Figtree, Lato } from "next/font/google";

/** Slack's own font, fetched only once Slack is on the phone. */
const lato = Lato({
  weight: ["400", "700", "900"],
  subsets: ["latin"],
  display: "swap",
  preload: false,
});
export const SLACK_FONT = lato.style.fontFamily;

/** The nearest public font to Discord's own. */
const figtree = Figtree({
  weight: ["400", "600", "700"],
  subsets: ["latin"],
  display: "swap",
  preload: false,
});
export const DISCORD_FONT = figtree.style.fontFamily;
