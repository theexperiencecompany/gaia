import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

// ---------------------------------------------------------------------------
// Text
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Copy
// ---------------------------------------------------------------------------

export const USE_CASE_LABELS = [
  "Founder",
  "Developer",
  "Marketer",
  "Student",
  "Executive",
] as const;

export const CONTRIBUTORS_FALLBACK = "Loading contributors...";

// ---------------------------------------------------------------------------
// Text blur-in, settled
// ---------------------------------------------------------------------------

/**
 * The rendered form of TextInner at rest: the accessible sr-only copy, then
 * the aria-hidden gradient span holding one padded span per word and one per
 * character. `pre` whitespace and the negative margins come from the component;
 * the animation is what reduced motion removes.
 */
export const settleText = <M>(
  h: H<M>,
  options: {
    readonly text: string;
    readonly as: "h1" | "h2" | "h3" | "span" | "div";
    readonly className?: string;
    readonly gradient?: string;
  },
): View.Content<M, never> => {
  const chars = Array.from(options.text);
  const groups: {
    readonly chars: readonly { readonly ch: string; readonly gid: number }[];
    readonly start: number;
    readonly isSpace: boolean;
  }[] = [];
  let word: { ch: string; gid: number }[] = [];
  let wordStart = 0;
  chars.forEach((ch, index) => {
    if (ch === " ") {
      if (word.length > 0) {
        groups.push({ chars: word, start: wordStart, isSpace: false });
        word = [];
      }
      groups.push({ chars: [{ ch, gid: index }], start: index, isSpace: true });
    } else {
      if (word.length === 0) wordStart = index;
      word.push({ ch, gid: index });
    }
  });
  if (word.length > 0) {
    groups.push({ chars: word, start: wordStart, isSpace: false });
  }

  const gradient = options.gradient;
  const inherit = gradient === undefined ? undefined : GRADIENT_INHERIT;
  const innerStyle =
    gradient === undefined
      ? undefined
      : `background-image:${gradient};-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;color:transparent`;

  const inner =
    gradient === undefined
      ? h.span.attr("aria-hidden", "true")
      : h.span.attr("aria-hidden", "true").attr("style", innerStyle ?? "");

  return h[options.as].class(options.className ?? "").children(
    h.span.class("sr-only").children(options.text),
    inner.children(
      groups.map((group) =>
        h.span
          .key(String(group.start))
          .style({
            display: group.isSpace ? "inline" : "inline-block",
            ...(inherit !== undefined && !group.isSpace ? inherit : {}),
          })
          .children(
            group.chars.map(({ ch, gid }) =>
              h.span
                .key(String(gid))
                .style({
                  display: "inline-block",
                  whiteSpace: "pre",
                  paddingBlock: "0.12em",
                  marginBlock: "-0.12em",
                  paddingInline: "0.05em",
                  marginInline: "-0.05em",
                  ...(inherit ?? {}),
                })
                .children(ch),
            ),
          ),
      ),
    ),
  );
};

const GRADIENT_INHERIT = {
  backgroundImage: "inherit",
  WebkitBackgroundClip: "inherit",
  WebkitTextFillColor: "inherit",
  backgroundClip: "inherit",
} as const;
