import { safeUrl } from "@shared/cards/safeUrl";
import type { z } from "zod";
import type { videoBlockSchema } from "../promptSpecs";

const YOUTUBE_HOSTS = new Set([
  "youtube.com",
  "www.youtube.com",
  "m.youtube.com",
  "music.youtube.com",
  "www.youtube-nocookie.com",
]);
const YOUTUBE_SHORT_HOST = "youtu.be";
const VIMEO_HOSTS = new Set(["vimeo.com", "www.vimeo.com", "player.vimeo.com"]);

/**
 * The provider's own player for a YouTube or Vimeo address; null for anything else.
 * csp-origins.test.ts reads the framed origins from the URLs assigned to `player`.
 */
function playerUrl(src: string): string | null {
  const url = safeUrl(src);
  if (!url) return null;
  const { hostname, pathname, searchParams } = url;

  if (YOUTUBE_HOSTS.has(hostname) || hostname === YOUTUBE_SHORT_HOST) {
    const id =
      hostname === YOUTUBE_SHORT_HOST
        ? pathname.slice(1)
        : (searchParams.get("v") ??
          pathname.match(/^\/(?:embed|shorts|live)\/([^/]+)$/)?.[1]);
    if (!id || !/^[\w-]+$/.test(id)) return null;
    const player = `https://www.youtube.com/embed/${id}`;
    return player;
  }

  if (VIMEO_HOSTS.has(hostname)) {
    // An unlisted video plays only with its hash, in the path or in `h`.
    const match = pathname.match(/^\/(?:video\/)?(\d+)(?:\/([\da-f]+))?$/);
    if (!match) return null;
    const player = `https://player.vimeo.com/video/${match[1]}`;
    const hash = match[2] ?? searchParams.get("h");
    return hash ? `${player}?h=${encodeURIComponent(hash)}` : player;
  }

  return null;
}

export function VideoBlockView(props: z.infer<typeof videoBlockSchema>) {
  const player = playerUrl(props.src);

  return player ? (
    // Third-party player — sandboxed to only what playback needs (own
    // scripts/storage, popups); no forms, no top nav. Cross-origin, so
    // `allow-same-origin` grants only the player's own storage.
    <iframe
      src={player}
      className="w-full max-w-2xl rounded-2xl aspect-video"
      sandbox="allow-scripts allow-same-origin allow-presentation allow-popups"
      allowFullScreen
      title={props.title ?? "video"}
    />
  ) : (
    <video
      src={props.src}
      poster={props.poster}
      controls
      className="w-full max-w-2xl rounded-2xl aspect-video object-cover"
    >
      <track kind="captions" />
    </video>
  );
}
