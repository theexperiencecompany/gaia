"use client";

import type { Suggestion } from "@shared/mascot/moments";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { STARTER_ICONS } from "@/features/chat/components/interface/sections/starterIcons";
import { useSuggestionDeck } from "@/features/chat/gaia/useSuggestionDeck";
import { useAppendToInput } from "@/stores/composerStore";

const CHANGE = { duration: 0.24, ease: [0.32, 0.72, 0, 1] } as const;

interface ChatSuggestionsProps {
  /** About the moment itself, before the usual ones. */
  first: readonly Suggestion[];
}

/** Things to ask for, three lines at a time; left alone, one quietly becomes another now and then. */
export function ChatSuggestions({ first }: Readonly<ChatSuggestionsProps>) {
  const appendToInput = useAppendToInput();
  const { shown, touching } = useSuggestionDeck(first);
  return (
    <section
      aria-label="Suggested tasks"
      className="flex w-full flex-col"
      {...touching}
    >
      {shown.map(({ prompt, icon }, line) => {
        const Icon = STARTER_ICONS[icon];
        return (
          // Its line, not its words: the words change in place.
          <div key={`line-${String(line)}`} className="min-h-11">
            <AnimatePresence mode="wait" initial={false}>
              <m.div
                key={prompt}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={CHANGE}
              >
                <GaiaButton
                  fullWidth
                  variant="ghost"
                  size="md"
                  shape="md"
                  onPress={() => appendToInput(prompt)}
                  tone="muted"
                  hoverTone="ink"
                  className="h-auto min-h-11 justify-start gap-3.5 text-left text-sm font-normal whitespace-normal"
                >
                  <Icon size={18} className="shrink-0 text-ink-faint" />
                  {prompt}
                </GaiaButton>
              </m.div>
            </AnimatePresence>
          </div>
        );
      })}
    </section>
  );
}
