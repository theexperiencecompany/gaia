"use client";

import { surfaceVariants } from "@shared/cards/surface";
import {
  forwardRef,
  type ReactNode,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { Press } from "@/components/card-kit/press";
import { TruncatedText } from "@/components/shared/TruncatedText";

export interface MentionListHandle {
  onKeyDown: (props: { event: KeyboardEvent }) => boolean;
}

export interface MentionListProps {
  items: string[];
  command: (name: string) => void;
  renderIcon?: (name: string) => ReactNode;
}

/**
 * Suggestion dropdown for the `@`-mention editor. Tiptap's suggestion utility
 * owns detection and positioning; this component only renders the list and,
 * via the imperative handle, drives keyboard selection (the editor forwards
 * its key events here while the dropdown is open).
 */
export const MentionList = forwardRef<MentionListHandle, MentionListProps>(
  ({ items, command, renderIcon }, ref) => {
    const [selected, setSelected] = useState(0);
    const activeRef = useRef<HTMLButtonElement>(null);

    // A new query yields a new list — start from the top. Render-phase
    // adjustment (React: "adjusting state when a prop changes") so the
    // reset commits with the same frame as the new items.
    const [prevItems, setPrevItems] = useState(items);
    if (items !== prevItems) {
      setPrevItems(items);
      setSelected(0);
    }

    // Keep the highlighted item visible when navigating past the fold.
    useEffect(() => {
      activeRef.current?.scrollIntoView({ block: "nearest" });
    }, [selected]);

    useImperativeHandle(
      ref,
      () => ({
        onKeyDown: ({ event }) => {
          if (items.length === 0) return false;
          if (event.key === "ArrowDown") {
            setSelected((i) => (i + 1) % items.length);
            return true;
          }
          if (event.key === "ArrowUp") {
            setSelected((i) => (i - 1 + items.length) % items.length);
            return true;
          }
          if (event.key === "Enter" || event.key === "Tab") {
            const name = items[selected];
            if (name) command(name);
            return true;
          }
          return false;
        },
      }),
      [items, selected, command],
    );

    if (items.length === 0) return null;

    return (
      <ul
        className={surfaceVariants({
          tone: "card",
          pad: "none",
          className: "max-h-52 w-64 overflow-y-auto p-1",
        })}
      >
        {items.map((name, idx) => (
          <li key={name}>
            <Press
              ref={idx === selected ? activeRef : undefined}
              onMouseDown={(e) => {
                e.preventDefault();
                command(name);
              }}
              onMouseEnter={() => setSelected(idx)}
              className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-1.5 text-left text-sm transition-colors ${
                idx === selected ? "bg-raised text-ink" : "text-ink-body"
              }`}
            >
              {renderIcon ? (
                <span className="inline-flex shrink-0 items-center">
                  {renderIcon(name)}
                </span>
              ) : null}
              <TruncatedText>{name}</TruncatedText>
            </Press>
          </li>
        ))}
      </ul>
    );
  },
);

MentionList.displayName = "MentionList";
