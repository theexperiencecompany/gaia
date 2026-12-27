"use client";

import { Spinner } from "@heroui/react";
import { ArrowUpRight01Icon } from "@icons";
import {
  AnimatePresence,
  domMax,
  LazyMotion,
  useMotionValue,
} from "motion/react";
import { useState } from "react";

import { LinkButton } from "@/components/shared/LinkButton";
import { DeckCard } from "@/features/tasks/components/deck/DeckCard";
import { DeckControls } from "@/features/tasks/components/deck/DeckControls";
import { DeckMessage } from "@/features/tasks/components/deck/DeckMessage";
import { UndoLine } from "@/features/tasks/components/deck/UndoLine";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { taskPath } from "@/features/tasks/constants";
import { useDeck } from "@/features/tasks/hooks/useDeck";
import { useSteadyHand } from "@/features/tasks/hooks/useSteadyHand";
import { groupTitle } from "@/features/tasks/model/askModel";
import type { Throw, Way } from "@/features/tasks/model/deckModel.types";

/** The cards you can see at once: the one in front and what waits behind it. */
const IN_SIGHT = 3;

/** The stack, the two ways to throw its front card, and a line to GAIA under it. */
export function DeckScreen({ token }: { token: string }) {
  const deck = useDeck(token);
  const hand = useSteadyHand();
  const [lean, setLean] = useState<Way>();
  /** The card you are choosing a time for. */
  const [choosing, setChoosing] = useState<string>();
  const pull = useMotionValue(0);
  const front = deck.waiting.at(0);

  if (deck.loaded.isPending)
    return (
      <div className="flex h-dvh items-center justify-center">
        <Spinner />
      </div>
    );
  if (deck.loaded.isError && deck.total === 0)
    return (
      <DeckMessage
        title="This link is over"
        line="Open GAIA to see what needs you."
      />
    );
  const undoLine = deck.undoable && (
    <UndoLine
      key={deck.undoable.taskId}
      undoable={deck.undoable}
      onUndo={deck.undo}
      onOver={deck.forgetUndo}
    />
  );
  if (!front)
    return (
      <DeckMessage
        title="That's everything"
        line="GAIA messages you when something else comes up."
      >
        {undoLine}
      </DeckMessage>
    );

  const onThrow = (toward: Way, what?: Throw) => {
    if (!what?.isReady || hand.isTooSoon()) return false;
    if (what.asksWhen) {
      setChoosing(front.id);
      return false;
    }
    if (what.opens) {
      window.location.assign(what.opens);
      return false;
    }
    setLean(undefined);
    hand.nextCame();
    deck.answer(front, toward, what);
    return true;
  };

  return (
    <LazyMotion features={domMax}>
      <main className="mx-auto flex h-dvh w-full max-w-md flex-col gap-4 overflow-hidden px-4 pt-4 pb-5 text-ink">
        <header className="flex h-8 shrink-0 items-center gap-2.5 px-1 text-sm text-ink-muted">
          <GaiaMark size={28} />
          {undoLine ?? groupTitle(front)}
          <span className="ml-auto flex shrink-0 items-center gap-1 tabular-nums">
            {deck.total - deck.waiting.length + 1} of {deck.total}
            <LinkButton
              isIconOnly
              href={taskPath(front.id)}
              size="sm"
              variant="quiet"
              tone="muted"
              hoverTone="ink"
              aria-label="Open in GAIA"
            >
              <ArrowUpRight01Icon className="size-4" />
            </LinkButton>
          </span>
        </header>
        <div className="relative mb-7 min-h-0 flex-1">
          <AnimatePresence custom={deck.way} initial={false}>
            {deck.waiting.slice(0, IN_SIGHT).map((task, place) => (
              <DeckCard
                key={task.id}
                task={task}
                place={place}
                layer={deck.waiting.length - place}
                pull={pull}
                deck={deck}
                onThrow={onThrow}
                onLean={setLean}
              />
            ))}
          </AnimatePresence>
        </div>
        <DeckControls
          key={front.id}
          task={front}
          deck={deck}
          lean={lean}
          onThrow={onThrow}
          isChoosing={choosing === front.id}
          onCancel={() => setChoosing(undefined)}
        />
      </main>
    </LazyMotion>
  );
}
