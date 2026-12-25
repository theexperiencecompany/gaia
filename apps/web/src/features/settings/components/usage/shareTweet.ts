import { SITE_URL } from "@/config/site";

/** Open the X/Twitter compose intent prefilled with `text` and the GAIA link. */
export function openTweetIntent(text: string): void {
  if (typeof window === "undefined") return;
  window.open(
    `https://twitter.com/intent/tweet?text=${encodeURIComponent(text)}&url=${encodeURIComponent(SITE_URL)}`,
    "_blank",
    "noopener,noreferrer",
  );
}
