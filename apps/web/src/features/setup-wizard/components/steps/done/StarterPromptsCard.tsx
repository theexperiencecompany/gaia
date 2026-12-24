"use client";

import { ArrowRight02Icon, SparklesIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import * as m from "motion/react-m";
import { useRouter } from "next/navigation";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useAppendToInput } from "@/stores/composerStore";
import { CARD_TRANSITION, CARD_VARIANTS, ITEM_VARIANTS } from "./doneMotion";
import type { StarterPrompt } from "./starterPrompts";

interface StarterPromptsCardProps {
  prompts: StarterPrompt[];
}

export function StarterPromptsCard({
  prompts,
}: Readonly<StarterPromptsCardProps>) {
  const router = useRouter();
  const appendToInput = useAppendToInput();

  return (
    <m.div
      variants={CARD_VARIANTS}
      transition={CARD_TRANSITION}
      className={surfaceVariants({ className: "w-full" })}
    >
      <div className="mb-3 flex items-center gap-2">
        <SparklesIcon size={14} className="text-ink-faint" />
        <p className="text-xs font-medium uppercase tracking-wider text-ink-faint">
          Try one to get started
        </p>
      </div>
      <m.div
        initial="hidden"
        animate="visible"
        variants={{
          hidden: {},
          visible: {
            transition: { staggerChildren: 0.06, delayChildren: 0.1 },
          },
        }}
        className="flex flex-col gap-2"
      >
        {prompts.map(({ prompt, icon: Icon }) => (
          <m.div key={prompt} variants={ITEM_VARIANTS}>
            <GaiaButton
              fullWidth
              variant="ghost"
              size="sm"
              shape="md"
              onPress={() => {
                appendToInput(prompt);
                router.push("/c");
              }}
              tone="body"
              hoverTone="ink"
              className="h-11 justify-start gap-3 text-sm font-normal"
            >
              <Icon size={18} className="shrink-0 text-ink-faint" />
              <span className="truncate text-left">{prompt}</span>
              <ArrowRight02Icon
                size={14}
                className="ml-auto shrink-0 text-ink-ghost"
              />
            </GaiaButton>
          </m.div>
        ))}
      </m.div>
    </m.div>
  );
}
