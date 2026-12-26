"use client";

import type { CSSProperties } from "react";
import type { BrowserNativeControl } from "@/types/features/browserTaskTypes";

export interface PageControlProps {
  control: BrowserNativeControl;
  style: CSSProperties;
  label: string;
  pick: (id: number, choice: number | string) => void;
}

/** Laid over its picture on the page, unseen. 16px stops iOS zooming on focus. */
export const PAGE_CONTROL_OVERLAY =
  "pointer-events-auto absolute z-10 cursor-pointer text-base opacity-0";

/** The page's own dropdown: a raw select, the only element a phone opens its own list for. */
export function PageList({
  control,
  style,
  label,
  pick,
}: Readonly<PageControlProps>) {
  const lines = control.options.map((option, line) => ({ ...option, line }));
  const groups = new Map<string, typeof lines>();
  for (const option of lines) {
    groups.set(option.group, [...(groups.get(option.group) ?? []), option]);
  }
  return (
    <select
      aria-label={label}
      tabIndex={-1}
      className={PAGE_CONTROL_OVERLAY}
      style={style}
      value={control.selected}
      onChange={(e) => pick(control.id, Number(e.target.value))}
    >
      {[...groups].map(([group, options]) => {
        const drawn = options.map((option) => (
          <option
            key={option.line}
            value={option.line}
            disabled={option.disabled}
            hidden={option.hidden}
          >
            {option.label}
          </option>
        ));
        return group ? (
          <optgroup key={group} label={group}>
            {drawn}
          </optgroup>
        ) : (
          drawn
        );
      })}
    </select>
  );
}
