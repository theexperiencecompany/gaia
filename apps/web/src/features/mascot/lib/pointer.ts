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

// A browser sends no pointer moves while a file is dragged, only these.
function onMove(event: PointerEvent | DragEvent) {
  lookAt(event.clientX, event.clientY);
}

let ruler: CanvasRenderingContext2D | null = null;

/** Follow the text being typed: about where its last line ends is close enough. */
function onType(event: Event) {
  const field = event.target;
  if (
    !(field instanceof HTMLTextAreaElement || field instanceof HTMLInputElement)
  )
    return;
  ruler ??= document.createElement("canvas").getContext("2d");
  if (!ruler) return;
  const style = getComputedStyle(field);
  ruler.font = style.font;
  const box = field.getBoundingClientRect();
  const left = Number.parseFloat(style.paddingLeft) || 0;
  const room = Math.max(1, box.width - left * 2);
  const line = field.value.slice(field.value.lastIndexOf("\n") + 1);
  const typed = ruler.measureText(line).width;
  const x =
    field instanceof HTMLInputElement ? Math.min(typed, room) : typed % room;
  lookAt(box.left + left + x, box.bottom - Math.min(box.height / 2, 20));
}

/** Hear where the pointer, a dragged file or the typing is, once a frame. One set of listeners serves every GAIA. */
export function followPointer(follow: Follower): () => void {
  if (followers.size === 0) {
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("dragover", onMove, {
      passive: true,
      capture: true,
    });
    window.addEventListener("input", onType, { passive: true, capture: true });
  }
  followers.add(follow);
  return () => {
    followers.delete(follow);
    if (followers.size > 0) return;
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("dragover", onMove, { capture: true });
    window.removeEventListener("input", onType, { capture: true });
    cancelAnimationFrame(frame);
    frame = 0;
  };
}
