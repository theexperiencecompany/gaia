import { skinThumb } from "@shared/mascot/composeLook";
import { SKINS } from "@/features/landing/components/home/gaias/skins";
import { artUrl } from "@/features/mascot/config/art";

/**
 * Deals this load's skins while the page is still being read, so the small GAIAs are different ones
 * every time and still there from the first paint. Goes before the first of them.
 */
export function DealSkins() {
  const pictures = SKINS.map((skin) => [skin, artUrl(skinThumb(skin))]);
  const script = `(()=>{const d=${JSON.stringify(pictures)};for(let i=d.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[d[i],d[j]]=[d[j],d[i]]}window.gaiaSkins=d.map(([skin])=>skin);window.dealGaia=(script,turn)=>{script.previousElementSibling.querySelector("img").src=d[turn%d.length][1]}})()`;
  return (
    <script
      suppressHydrationWarning
      // biome-ignore lint/security/noDangerouslySetInnerHtml: our own constant names and addresses, run before the page is drawn
      dangerouslySetInnerHTML={{ __html: script }}
    />
  );
}

/** Follows a small GAIA in the page's HTML, and puts it in the skin it was dealt. */
export function DealtTo({ turn }: Readonly<{ turn: number }>) {
  return (
    <script
      suppressHydrationWarning
      // biome-ignore lint/security/noDangerouslySetInnerHtml: a number of ours, run before the page is drawn
      dangerouslySetInnerHTML={{
        __html: `dealGaia(document.currentScript,${turn})`,
      }}
    />
  );
}
