import {
  MASCOT_ANIMATION_URL,
  MASCOT_WASM_URL,
} from "@/features/mascot/config/urls";

const START = `window.gaiaFiles??={};for(const u of ${JSON.stringify([MASCOT_ANIMATION_URL, MASCOT_WASM_URL])}){const f=fetch(u,{priority:"low"});f.catch(()=>{});gaiaFiles[new URL(u,location.href).href]=f}`;

/**
 * Starts on GAIA's files with the page, behind what the page needs first; sign-in/mascot.ts takes them over.
 * Not a preload: Safari downloads the file again when the code asks before the preload is done.
 */
export function EarlyMascotFiles() {
  return (
    <script
      suppressHydrationWarning
      // biome-ignore lint/security/noDangerouslySetInnerHtml: our own files' addresses, asked for before any code has loaded
      dangerouslySetInnerHTML={{ __html: START }}
    />
  );
}
