import type { PointerEvent } from "react";

/**
 * Names a row in full on hover, only when some of it is cut off. The row's text
 * sits under its press target, so a title on the text itself never shows.
 */
export function titleWhenClipped(event: PointerEvent<HTMLElement>) {
  const row = event.currentTarget;
  row.title = [...row.querySelectorAll<HTMLElement>("[data-full]")]
    .flatMap((text) =>
      text.scrollWidth > text.clientWidth ? (text.dataset.full ?? []) : [],
    )
    .join("\n");
}
