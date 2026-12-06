"use client";

import { useAIAutocomplete } from "@magicx-eng/ai-autocomplete-react";
import * as m from "motion/react-m";
import { useEffect, useMemo, useRef } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useComposerTextActions, useInputText } from "@/stores/composerStore";

const MAX_OPTIONS = 3;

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

interface IntentSuggestionsProps {
  /**
   * "below" sits under the composer on the new-chat page and replaces the
   * starter prompts. "above" sits between the transcript and the composer on
   * a conversation.
   */
  placement: "above" | "below";
}

export default function IntentSuggestions({
  placement,
}: IntentSuggestionsProps) {
  const inputText = useInputText();
  const { setInputText } = useComposerTextActions();
  const apiKey = process.env.NEXT_PUBLIC_INTENT1_PUBLIC_KEY;

  const { suggestions, handleTextChange, setFocused } = useAIAutocomplete({
    apiConfig: apiKey ? { apiKey } : undefined,
    dropdownTrigger: "hidden",
    startingState: false,
    showOptionIcons: false,
    language: "en-US",
  });

  // GAIA still owns the textarea; feed the store's value to the suggestion
  // session instead of spreading the SDK's input props onto it.
  const pushText = useRef(handleTextChange);
  const pushFocus = useRef(setFocused);

  useEffect(() => {
    pushText.current = handleTextChange;
    pushFocus.current = setFocused;
  });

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

  const options = useMemo(() => {
    const question = suggestions.find((item) => item.options?.length);
    return (question?.options ?? [])
      .filter((option) => option.is_tappable !== false)
      .slice(0, MAX_OPTIONS);
  }, [suggestions]);

  if (!apiKey || !shouldQuery || options.length === 0) return null;

  const handlePick = (text: string) => {
    const base = inputText.trimEnd();
    setInputText(base ? `${base} ${text}` : text);
  };

  if (placement === "below") {
    return (
      <section aria-label="Suggested tasks" className="mt-8 w-full max-w-lg">
        <m.div
          animate="visible"
          className="flex flex-col gap-1"
          initial="hidden"
          variants={{
            visible: { transition: { staggerChildren: 0.05 } },
          }}
        >
          {options.map((option) => (
            <m.div
              key={`${option.text}-${option.value ?? ""}`}
              variants={{
                hidden: { opacity: 0, y: 8 },
                visible: { opacity: 1, y: 0 },
              }}
            >
              <GaiaButton
                className="h-10 w-full justify-start gap-3 text-sm font-normal"
                fullWidth
                hoverTone="strong"
                onPress={() => handlePick(option.text)}
                shape="md"
                size="sm"
                tone="muted"
                variant="ghost"
              >
                <Sparkle className="size-[18px] shrink-0 text-zinc-500" />
                <span className="truncate">{option.text}</span>
              </GaiaButton>
            </m.div>
          ))}
        </m.div>
      </section>
    );
  }

  return (
    <m.div
      animate={{ opacity: 1, y: 0 }}
      className="mx-auto flex w-full max-w-(--breakpoint-lg) flex-wrap gap-2 px-2 pb-2 sm:px-4"
      initial={{ opacity: 0, y: 6 }}
      transition={{ duration: 0.18, ease: [0.2, 0.8, 0.2, 1] }}
    >
      {options.map((option) => (
        <m.div
          key={`${option.text}-${option.value ?? ""}`}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
        >
          <GaiaButton
            className="text-xs outline-1 outline-zinc-700 transition-colors outline-dashed hover:bg-zinc-700"
            hoverTone="foreground"
            onPress={() => handlePick(option.text)}
            size="sm"
            tone="muted"
            variant="ghost"
          >
            {option.text}
          </GaiaButton>
        </m.div>
      ))}
    </m.div>
  );
}
