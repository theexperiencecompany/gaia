"use client";

import { useAIAutocomplete } from "@magicx-eng/ai-autocomplete-react";
import * as m from "motion/react-m";
import { useEffect, useMemo, useRef, useState } from "react";

const MAX_OPTIONS = 3;

interface IntentSuggestionsProps {
  inputText: string;
  visible: boolean;
  placement: "inline" | "above";
  onPick: (text: string) => void;
}

function Sparkle({ className }: { className?: string }) {
  return (
    <svg
      aria-hidden
      className={className}
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.5"
      viewBox="0 0 24 24"
    >
      <path d="M12 3.5 13.7 8.3 18.5 10 13.7 11.7 12 16.5 10.3 11.7 5.5 10 10.3 8.3 12 3.5Z" />
      <path d="M18.5 15.5 19.2 17.3 21 18 19.2 18.7 18.5 20.5 17.8 18.7 16 18 17.8 17.3 18.5 15.5Z" />
    </svg>
  );
}

function OptionIcon() {
  return (
    <svg
      aria-hidden
      className="size-3 shrink-0 text-zinc-500 transition-colors group-hover:text-zinc-300"
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeWidth="1.5"
      viewBox="0 0 24 24"
    >
      <path d="M12 5v14M5 12h14" />
    </svg>
  );
}

export default function IntentSuggestions({
  inputText,
  visible,
  placement,
  onPick,
}: IntentSuggestionsProps) {
  const apiKey = process.env.NEXT_PUBLIC_INTENT1_PUBLIC_KEY;
  const { suggestions, isLoading, handleTextChange, setFocused } =
    useAIAutocomplete({
      apiConfig: apiKey ? { apiKey } : undefined,
      dropdownTrigger: "hidden",
      startingState: false,
      showOptionIcons: false,
      language: "en-US",
    });

  // The SDK owns a suggestion session, GAIA still owns the textarea. Feed the
  // store's value to the core instead of spreading inputProps onto it.
  const pushText = useRef(handleTextChange);
  const pushFocus = useRef(setFocused);
  pushText.current = handleTextChange;
  pushFocus.current = setFocused;

  const query = inputText.trim();
  const shouldQuery = query.length > 0 && !query.startsWith("/");

  useEffect(() => {
    if (!apiKey) return;
    if (!shouldQuery) {
      pushFocus.current(false);
      return;
    }
    pushText.current(inputText);
    pushFocus.current(true);
  }, [apiKey, inputText, shouldQuery]);

  const [dismissedFor, setDismissedFor] = useState<string | null>(null);
  useEffect(() => {
    setDismissedFor(null);
  }, [inputText]);

  const question = useMemo(
    () => suggestions.find((item) => (item.options?.length ?? 0) > 0),
    [suggestions],
  );

  const options = useMemo(
    () =>
      (question?.options ?? [])
        .filter((option) => option.is_tappable !== false)
        .slice(0, MAX_OPTIONS),
    [question],
  );

  if (!apiKey || !visible || !shouldQuery || dismissedFor === query) {
    return null;
  }

  if (options.length === 0) {
    if (!isLoading) return null;

    return (
      <div
        className={
          placement === "above"
            ? "mb-2 flex items-center gap-2 rounded-2xl border border-white/[0.08] bg-[#141518]/95 px-3 py-3 shadow-[0_18px_50px_-20px_rgba(0,0,0,0.9)] backdrop-blur-xl"
            : "flex items-center gap-2 px-3 pt-1.5 pb-1"
        }
      >
        <Sparkle className="size-3.5 animate-pulse text-zinc-500" />
        <span className="h-6 w-28 animate-pulse rounded-full bg-zinc-800" />
        <span className="h-6 w-36 animate-pulse rounded-full bg-zinc-800/70" />
        <span className="hidden h-6 w-24 animate-pulse rounded-full bg-zinc-800/50 sm:block" />
      </div>
    );
  }

  const chips = options.map((option) => (
    <button
      className="group inline-flex max-w-[260px] shrink-0 items-center gap-1.5 rounded-full border border-zinc-700/70 bg-zinc-800/70 px-2.5 py-1.5 text-left text-xs font-light text-zinc-200 transition-colors hover:border-zinc-600 hover:bg-zinc-700/80 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-500"
      key={`${option.text}-${option.value ?? ""}`}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => onPick(option.text)}
      type="button"
    >
      <OptionIcon />
      <span className="truncate">{option.text}</span>
    </button>
  ));

  if (placement === "inline") {
    const primary = options[0];
    const extra = options.length - 1;

    return (
      <div className="flex min-w-0 items-center gap-1.5 px-2 pt-1 pb-0.5">
        <Sparkle className="size-3.5 shrink-0 text-zinc-500" />
        <button
          className="group flex min-w-0 flex-1 items-center gap-1.5 rounded-xl px-1.5 py-1 text-left transition-colors hover:bg-zinc-700/30"
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => onPick(primary.text)}
          type="button"
        >
          <OptionIcon />
          <span className="truncate text-xs font-light text-zinc-300 group-hover:text-zinc-100">
            {primary.text}
          </span>
          {extra > 0 ? (
            <span className="ml-auto shrink-0 text-[10px] font-medium text-zinc-500">
              +{extra}
            </span>
          ) : null}
        </button>
      </div>
    );
  }

  return (
    <div className="mx-auto w-1/2 max-sm:w-full">
      <m.div
        animate={{ opacity: 1, y: 0 }}
        className="relative mb-2 overflow-hidden rounded-2xl border border-white/10 bg-zinc-900/95 shadow-2xl backdrop-blur-xl"
        initial={{ opacity: 0, y: 6 }}
        transition={{ duration: 0.18, ease: [0.2, 0.8, 0.2, 1] }}
      >
        <div className="pointer-events-none absolute inset-x-8 top-0 h-px bg-gradient-to-r from-transparent via-white/20 to-transparent" />
        <div className="flex items-center gap-2 px-3 pt-2.5 pb-1">
          <Sparkle className="size-3.5 text-zinc-400" />
          <span className="text-[11px] font-medium tracking-[0.14em] text-zinc-500 uppercase">
            Suggestions
          </span>
          {question?.text ? (
            <span className="truncate text-[11px] font-light text-zinc-500">
              · {question.text}
            </span>
          ) : null}
          <button
            aria-label="Dismiss suggestions"
            className="ml-auto flex size-6 items-center justify-center rounded-full text-zinc-500 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
            onClick={() => setDismissedFor(query)}
            type="button"
          >
            <svg
              aria-hidden
              className="size-3.5"
              fill="none"
              stroke="currentColor"
              strokeLinecap="round"
              strokeWidth="1.5"
              viewBox="0 0 24 24"
            >
              <path d="M6 6l12 12M18 6 6 18" />
            </svg>
          </button>
        </div>
        <div className="flex flex-wrap gap-1.5 px-3 pt-1 pb-3">{chips}</div>
      </m.div>
    </div>
  );
}
