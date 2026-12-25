type Follower = (x: number, y: number) => void;

const followers = new Set<Follower>();
let frame = 0;
let latest: { x: number; y: number } | null = null;

function tell() {
  frame = 0;
  if (!latest) return;
  for (const follow of followers) follow(latest.x, latest.y);
}

/** Turn every GAIA towards a point on the screen, as if the pointer were there. */
export function lookAt(x: number, y: number) {
  latest = { x, y };
  frame ||= requestAnimationFrame(tell);
}

function onMove(event: PointerEvent) {
  lookAt(event.clientX, event.clientY);
}

/** Hear where the pointer is, once a frame. One listener serves every GAIA. */
export function followPointer(follow: Follower): () => void {
  if (followers.size === 0)
    window.addEventListener("pointermove", onMove, { passive: true });
  followers.add(follow);
  return () => {
    followers.delete(follow);
    if (followers.size > 0) return;
    window.removeEventListener("pointermove", onMove);
    cancelAnimationFrame(frame);
    frame = 0;
  };
}
