"use client";

import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import type { Deck } from "@/features/tasks/hooks/useDeck";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { filesLeftOut, keyOf, ticksOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import {
  laterOf,
  neededOf,
  noOf,
  sayingOf,
  yesOf,
} from "@/features/tasks/model/deckModel";
import type { CardEdits } from "@/features/tasks/model/deckModel.types";
import { toast } from "@/lib/toast";

/** What a card needs of its deck. */
export type CardDeck = Pick<Deck, "rewrite" | "say">;

/** One card of the deck with what you did to it, and what each way to answer it comes to. */
export function useDeckCard(task: AskingTask, { rewrite, say }: CardDeck) {
  const kept = useKeptEdits(keyOf(task));
  const { fields, made } = useAskEdits(kept, (...change) =>
    rewrite(task.id, ...change),
  );
  const ticks = ticksOf(
    task.ask.actions.map(({ id }) => id),
    kept,
  );
  const edits: CardEdits = { ...kept.edits, ticked: ticks.ticked };
  const saying = sayingOf(task, edits);
  const yes = yesOf(task, edits);
  const without = filesLeftOut(task, ticks.ticked, kept);

  /** Changes what the card says, or answers it when it says nothing of its own. */
  const onSay = async (words: string): Promise<boolean> => {
    if (!saying?.texts) return say(task, words, ticks.ticked);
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
    ticks,
    isChanging: made.isChanging,
    yes:
      yes?.body && without.length > 0
        ? { ...yes, body: { ...yes.body, without_files: without } }
        : yes,
    needed: neededOf(task, edits),
    no: noOf(task, edits),
    later: laterOf(task),
    saying: saying?.label,
    onSay,
  };
}

export type DeckCardState = ReturnType<typeof useDeckCard>;
