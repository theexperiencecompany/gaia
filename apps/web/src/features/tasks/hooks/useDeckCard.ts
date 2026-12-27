"use client";

import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import type { Deck } from "@/features/tasks/hooks/useDeck";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { asking, keyOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { laterOf, sayingOf, throwsOf } from "@/features/tasks/model/deckModel";
import { toast } from "@/lib/toast";

/** What a card needs of its deck. */
export type CardDeck = Pick<Deck, "rewrite" | "say">;

/** One card of the deck with what you did to it, and what each way to answer it comes to. */
export function useDeckCard(task: AskingTask, { rewrite, say }: CardDeck) {
  const kept = useKeptEdits(keyOf(task));
  const { fields, made } = useAskEdits(task, kept, (...change) =>
    rewrite(task.id, ...change),
  );
  const saying = sayingOf(task, made);

  /** Changes what the card says, or answers it when it says nothing of its own. */
  const onSay = async (words: string): Promise<boolean> => {
    if (!saying?.texts)
      return asking(kept, words, say(task, words, made.ticked));
    const [text, ...others] = saying.texts;
    if (others.length > 0) {
      await fields.same.run(words, saying.texts);
      return true;
    }
    try {
      const changed = await fields.onRewrite(text.now, words, {
        to: text.to,
        approvalIds: task.ask.draft ? [] : [text.id],
      });
      if (changed === null) return true;
      if (task.ask.draft) fields.onWords(changed);
      else fields.own.set(text.id, changed);
      return true;
    } catch {
      toast.error("That change didn't work. The text is as it was.");
      return false;
    }
  };

  return {
    fields,
    isChanging: made.isChanging,
    ...throwsOf(task, made),
    later: laterOf(task),
    saying: saying?.label,
    asking: kept.edits.asking,
    onSay,
  };
}

export type DeckCardState = ReturnType<typeof useDeckCard>;
