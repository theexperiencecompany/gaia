/** Splits a card's web Tailwind classes into what a phone's box and its text each need. */

export interface NativeClasses {
  /** Classes for the view itself. */
  box: string;
  /** Text styles; web inherits them from the box, a phone must hand them to each text. */
  text: string;
  /** Line limit from `truncate` or `line-clamp-N`. */
  lines: number | undefined;
  /** Column count of a CSS grid, which a phone lays out as rows. */
  columns: number | undefined;
  /** Pixels each sibling slides under the one before it; a phone's gap cannot be negative. */
  overlap: number | undefined;
  /** Classes for the line above every child but the first; a phone has no divide utilities. */
  divider: string | undefined;
}

const SPACING_UNIT_PX = 4;

/** Narrower than the smallest supported phone's card, so a wider minimum must become full width. */
const PHONE_CARD_WIDTH_PX = 300;

const POINTER_ONLY =
  /^(?:(?:group|peer)(?:\/\S+)?$|(?:group-|peer-)?(?:hover|focus|focus-visible|active)(?:\/[^:]+)?:|cursor-|transition|duration-|ease-|select-|outline|will-change-|scrollbar-)/;
const REVEALED_ON_HOVER = /^(?:group-)?hover(?:\/[^:]+)?:opacity-/;
const TEXT_STYLE =
  /^(?:text-|font-|leading-|tracking-|whitespace-|break-|decoration-|underline|line-through|no-underline|italic|not-italic|uppercase|lowercase|capitalize|normal-case|tabular-nums|antialiased)/;
const SIBLING_SPACE = /^space-[xy]-(\d\S*)$/;
const SIBLING_OVERLAP = /^-space-x-(\d+(?:\.\d+)?)$/;
const DIVIDE_COLOR = /^divide-((?!y$|x$).+)$/;
const LINE_CLAMP = /^line-clamp-(\d+)$/;
const GRID_COLUMNS = /^grid-cols-(\d+)$/;
const MIN_WIDTH_PX = /^min-w-\[(\d+)px\]$/;
const FLEX_DIRECTION = /^flex-(?:row|col)/;
const FULL_WIDTH = new Set(["w-full", "w-screen"]);
const FIT_CONTENT = new Set(["w-fit", "inline-block"]);

function boxClasses(classes: readonly string[]): string {
  const isRow = !classes.some((name) => FLEX_DIRECTION.test(name));
  // A phone's flex children have no width to fit to, so a card that only caps its width fills the chat.
  const fillsPhone = classes.some(
    (name) =>
      name.startsWith("max-w-") ||
      Number(MIN_WIDTH_PX.exec(name)?.[1] ?? 0) >= PHONE_CARD_WIDTH_PX,
  );
  // Desktop caps a card's width; on a phone every full-width card is as wide as the chat.
  const isFullWidth = classes.some((name) => FULL_WIDTH.has(name));
  const row = isRow ? ["flex-row"] : [];
  const box = classes.flatMap((name) => {
    if (name === "flex") return ["flex", ...row];
    if (name === "inline-flex") return ["flex", "self-start", ...row];
    // A card on a phone sits inside the chat's margins, never edge to edge.
    if (name === "w-screen") return ["w-full"];
    if (isFullWidth && name.startsWith("max-w-")) return [];
    if (FIT_CONTENT.has(name)) return fillsPhone ? [] : ["self-start"];
    if (fillsPhone && MIN_WIDTH_PX.test(name)) return ["w-full"];
    const space = SIBLING_SPACE.exec(name);
    return space ? [`gap-${space[1]}`] : [name];
  });
  return box.join(" ");
}

/** Adapt one web class string for the phone; the card itself never branches on platform. */
export function nativeClasses(className = ""): NativeClasses {
  const all = className.split(/\s+/).filter(Boolean);
  const revealed = all.some((name) => REVEALED_ON_HOVER.test(name));
  const box: string[] = [];
  const text: string[] = [];
  let lines: number | undefined;
  let columns: number | undefined;
  let overlap: number | undefined;
  let divider: string | undefined;

  for (const name of all) {
    const clamp = LINE_CLAMP.exec(name);
    const grid = GRID_COLUMNS.exec(name);
    const line = DIVIDE_COLOR.exec(name);
    const under = SIBLING_OVERLAP.exec(name);
    if (name === "truncate") lines = 1;
    else if (clamp) lines = Number(clamp[1]);
    else if (grid) columns = Number(grid[1]);
    else if (under) overlap = Number(under[1]) * SPACING_UNIT_PX;
    else if (line) divider = `border-t border-${line[1]}`;
    else if (name === "grid" || name === "divide-y") continue;
    else if (POINTER_ONLY.test(name)) continue;
    else if (revealed && name === "opacity-0") continue;
    else if (TEXT_STYLE.test(name)) text.push(name);
    else box.push(name);
  }
  return {
    box: boxClasses(box),
    text: text.join(" "),
    lines,
    columns,
    overlap,
    divider,
  };
}
