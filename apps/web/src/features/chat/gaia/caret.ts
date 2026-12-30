let ruler: CanvasRenderingContext2D | null = null;
const fontCache = new WeakMap<HTMLTextAreaElement, string>();

/** About how far beside the middle of a message box its caret is, in pixels; near enough to look at. */
export function caretBeside(box: HTMLTextAreaElement): number {
  ruler ??= document.createElement("canvas").getContext("2d");
  if (!ruler || box.clientWidth === 0) return 0;
  let font = fontCache.get(box);
  if (!font) {
    font = getComputedStyle(box).font;
    fontCache.set(box, font);
  }
  ruler.font = font;
  const line = box.value.slice(0, box.selectionStart).split("\n").at(-1) ?? "";
  return (
    (ruler.measureText(line).width % box.clientWidth) - box.clientWidth / 2
  );
}
