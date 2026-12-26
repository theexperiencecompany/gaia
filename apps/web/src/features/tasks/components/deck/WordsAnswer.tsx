"use client";

import { TextArea } from "@heroui/react";
import { ArrowUp02Icon, Clock01Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";

/** The foot of a card only words can answer: the answer is the main thing, and later stands beside it. */
export function WordsAnswer({
  later,
  onLater,
  onAnswer,
}: {
  later: string;
  onLater: () => void;
  /** Settles false when the words did not get through, and they stay to be sent again. */
  onAnswer: (words: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  const [isSending, setIsSending] = useState(false);
  const said = text.trim();
  const answer = async () => {
    if (!said || isSending) return;
    setIsSending(true);
    if (await onAnswer(said)) setText("");
    setIsSending(false);
  };
  return (
    <div className="shrink-0 space-y-3">
      <TextArea
        fullWidth
        aria-label="Your answer"
        placeholder="Type your answer"
        dir="auto"
        rows={2}
        value={text}
        onChange={(event) => setText(event.target.value)}
        className={inputVariants({
          variant: "sunken",
          placeholder: "muted",
          className: toneVariants({
            tone: "strong",
            className: shapeVariants({
              shape: "xl",
              // Safari zooms the page into a field set smaller than this.
              className:
                "field-sizing-content max-h-40 min-h-20 resize-none px-4 py-3 text-base leading-6",
            }),
          }),
        })}
      />
      <div className="flex items-center gap-2">
        <GaiaButton
          variant="default-soft"
          onPress={onLater}
          className="h-12 shrink-0"
        >
          <Clock01Icon className="size-5" />
          {later}
        </GaiaButton>
        <GaiaButton
          variant="primary"
          isPending={isSending}
          isDisabled={!said}
          onPress={() => void answer()}
          className="h-12 min-w-0 flex-1"
        >
          <ArrowUp02Icon className="size-5" />
          Answer
        </GaiaButton>
      </div>
    </div>
  );
}
