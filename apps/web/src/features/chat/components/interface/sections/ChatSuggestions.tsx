import type { Suggestion } from "@shared/mascot/moments";
import * as m from "motion/react-m";
import type React from "react";
import { useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import {
  pickStarterPrompts,
  type StarterPrompt,
  withFirst,
} from "@/features/chat/components/interface/sections/starterPrompts";
import { useAppendToInput } from "@/stores/composerStore";

const NONE: readonly Suggestion[] = [];

interface ChatSuggestionsProps {
  /** About the moment itself, before the usual ones. */
  first?: readonly Suggestion[] | undefined;
}

export const ChatSuggestions: React.FC<ChatSuggestionsProps> = ({
  first = NONE,
}) => {
  const profession = useCurrentUser()?.onboarding?.preferences?.profession;
  const appendToInput = useAppendToInput();
  // Picked post-mount: Math.random during render made server and client
  // disagree on every load (hydration mismatch → discarded server tree).
  const [prompts, setPrompts] = useState<StarterPrompt[]>([]);

  useEffect(() => {
    setPrompts(pickStarterPrompts(profession));
  }, [profession]);
  const shown = withFirst(first, prompts);

  if (shown.length === 0) return null;

  return (
    <section className="mt-8 w-full max-w-lg" aria-label="Suggested tasks">
      <m.div
        initial="hidden"
        animate="visible"
        variants={{
          visible: {
            transition: {
              staggerChildren: 0.05,
            },
          },
        }}
        className="flex flex-col gap-1"
      >
        {shown.map(({ prompt, icon: Icon }) => (
          <m.div
            key={prompt}
            variants={{
              hidden: { opacity: 0, y: 8 },
              visible: { opacity: 1, y: 0 },
            }}
          >
            <GaiaButton
              fullWidth
              variant="ghost"
              size="sm"
              shape="md"
              onPress={() => appendToInput(prompt)}
              tone="muted"
              hoverTone="ink"
              className="h-10 justify-start gap-3 text-sm font-normal"
            >
              <Icon size={18} className="shrink-0 text-ink-faint" />
              {prompt}
            </GaiaButton>
          </m.div>
        ))}
      </m.div>
    </section>
  );
};

ChatSuggestions.displayName = "ChatSuggestions";
