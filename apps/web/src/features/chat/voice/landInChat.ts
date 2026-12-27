const LANDING = { duration: 560, easing: "cubic-bezier(0.22, 1, 0.36, 1)" };
/** The chat may draw its new row a few frames late. */
const MOST_FRAMES = 20;

/** What you said leaves the place you said it in and lands in the chat, as the message it has become. */
export function landInChat(from: DOMRect, messageId: string, frames = 0): void {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const bubble = document
    .getElementById(messageId)
    ?.querySelector<HTMLElement>(".imessage-from-me");
  if (!bubble) {
    if (frames < MOST_FRAMES)
      requestAnimationFrame(() => landInChat(from, messageId, frames + 1));
    return;
  }
  const to = bubble.getBoundingClientRect();
  // A copy flies: a row of the chat cuts off whatever leaves it.
  const copy = bubble.cloneNode(true) as HTMLElement;
  Object.assign(copy.style, {
    position: "fixed",
    left: `${to.left}px`,
    top: `${to.top}px`,
    width: `${to.width}px`,
    margin: "0",
    zIndex: "30",
    pointerEvents: "none",
  });
  copy.setAttribute("aria-hidden", "true");
  document.body.append(copy);
  bubble.style.visibility = "hidden";
  const x = from.left + from.width / 2 - (to.left + to.width / 2);
  const y = from.top + from.height / 2 - (to.top + to.height / 2);
  const land = () => {
    bubble.style.visibility = "";
    copy.remove();
  };
  copy
    .animate(
      [
        { translate: `${x}px ${y}px`, opacity: 0, filter: "blur(8px)" },
        { opacity: 1, filter: "blur(0)", offset: 0.3 },
        { translate: "0 0", opacity: 1, filter: "blur(0)" },
      ],
      LANDING,
    )
    .finished.then(land, land);
}
