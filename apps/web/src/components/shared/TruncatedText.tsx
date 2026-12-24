"use client";

import { Tooltip } from "@heroui/react";
import { useState } from "react";
import { useIsTruncated } from "@/hooks/ui/useIsTruncated";
import { cn } from "@/lib/utils";

type Lines = 1 | 2;

interface Clamp {
  className: string;
  overflows: (element: HTMLElement) => boolean;
}

// One line cuts sideways and a clamp cuts downward, so each is measured on its own axis.
const CLAMPS: Record<Lines, Clamp> = {
  1: {
    className: "block truncate",
    overflows: (element) => element.scrollWidth > element.clientWidth,
  },
  2: {
    className: "line-clamp-2 break-words",
    overflows: (element) => element.scrollHeight > element.clientHeight,
  },
};

const CONTROL_SELECTOR =
  "button, a[href], [role='button'], [role='link'], [role='option'], [role='menuitem']";

// Inside a row that is itself a button or link, the row stays the one focus stop.
const HOVER_ONLY = { tabIndex: undefined, role: undefined };

/** Whether the text sits inside a control; its span's parent is the text's own box, so the search starts above that. */
function isInsideControl(text: HTMLElement | null) {
  return text?.parentElement?.parentElement?.closest(CONTROL_SELECTOR) != null;
}

interface TruncatedTextProps {
  children: string;
  /** The whole text when children already shortens it, as "Only sent to a.io and 2 more" does. */
  fullText?: string;
  lines?: Lines;
  /** Typography and layout for the text's box; the clamp itself is the component's. */
  className?: string;
}

/** Text cut to its lines, with the whole of it in a tooltip whenever any part is hidden. */
export function TruncatedText({
  children,
  fullText = children,
  lines = 1,
  className,
}: Readonly<TruncatedTextProps>) {
  const clamp = CLAMPS[lines];
  const [textElement, setTextElement] = useState<HTMLSpanElement | null>(null);
  const isTruncated = useIsTruncated(textElement, clamp.overflows, children);
  const boxClassName = cn("block min-w-0 max-w-full", className);
  const text = (
    <span ref={setTextElement} className={clamp.className}>
      {children}
    </span>
  );

  // Text the reader sees whole stays plain: no tab stop, no button role.
  if (!isTruncated && fullText === children)
    return <div className={boxClassName}>{text}</div>;

  const hoverOnly = isInsideControl(textElement);
  return (
    <Tooltip>
      <Tooltip.Trigger
        className={boxClassName}
        render={(props) => (
          <div {...props} {...(hoverOnly ? HOVER_ONLY : {})} />
        )}
      >
        {text}
      </Tooltip.Trigger>
      <Tooltip.Content>{fullText}</Tooltip.Content>
    </Tooltip>
  );
}
