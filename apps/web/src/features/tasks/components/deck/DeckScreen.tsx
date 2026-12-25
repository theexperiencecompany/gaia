"use client";

import { Spinner } from "@heroui/react";
import {
  AnimatePresence,
  domMax,
  LazyMotion,
  useMotionValue,
} from "motion/react";
import { useState } from "react";

import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { DeckCard } from "@/features/tasks/components/deck/DeckCard";
import { DeckControls } from "@/features/tasks/components/deck/DeckControls";
import { DeckMessage } from "@/features/tasks/components/deck/DeckMessage";
import { UndoLine } from "@/features/tasks/components/deck/UndoLine";
import { useDeck } from "@/features/tasks/hooks/useDeck";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import {
  type CardEdits,
  laterOf,
  noOf,
  sayingOf,
  type Throw,
  type Way,
  yesOf,
} from "@/features/tasks/model/deckModel";

/** The cards you can see at once: the one in front and what waits behind it. */
const IN_SIGHT = 3;

const editsOf = (task: AskingTask): CardEdits => ({
  ticked: task.ask.actions.map(({ id }) => id),
});

/** The stack, the two ways to throw its front card, and a line to GAIA under it. */
export function DeckScreen({ token }: { token: string }) {
  const deck = useDeck(token);
  const [edits, setEdits] = useState<Record<string, CardEdits>>({});
  const [way, setWay] = useState<Way>("yes");
  const [lean, setLean] = useState<Way>();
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
  if (!front && !deck.undoable)
    return (
      <DeckMessage
        title="That's everything"
        line="GAIA messages you when something else comes up."
      />
    );

  const editsFor = (task: AskingTask) => edits[task.id] ?? editsOf(task);
  const now = front && editsFor(front);
  const yes = front && now && yesOf(front, now);
  const no = front && now && noOf(front, now);

  const go = (toward: Way, what?: Throw) => {
    if (!front || !what || deck.isRewriting(front)) return false;
    if (what.opens) {
      window.location.assign(what.opens);
      return false;
    }
    setWay(toward);
    setLean(undefined);
    deck.answer(front, what);
    return true;
  };
  const onThrow = (toward: Way) =>
    go(toward, toward === "yes" ? yes : front && laterOf(front));

  return (
    <LazyMotion features={domMax}>
      <main className="mx-auto flex h-dvh w-full max-w-md flex-col gap-4 overflow-hidden px-4 pt-4 pb-5 text-ink">
        <header className="flex h-8 shrink-0 items-center gap-2.5 px-1 text-sm text-ink-muted">
          <AppMark id="gaia" size={24} />
          {deck.undoable ? (
            <UndoLine
              key={deck.undoable.taskId}
              undoable={deck.undoable}
              onUndo={deck.undo}
              onOver={deck.forgetUndo}
            />
          ) : (
            "Needs you"
          )}
          {front && (
            <span className="ml-auto shrink-0 tabular-nums">
              {deck.total - deck.waiting.length + 1} of {deck.total}
            </span>
          )}
        </header>
        <div className="relative mb-7 min-h-0 flex-1">
          <AnimatePresence custom={way} initial={false}>
            {deck.waiting.slice(0, IN_SIGHT).map((task, place) => (
              <DeckCard
                key={task.id}
                task={task}
                place={place}
                layer={deck.waiting.length - place}
                way={way}
                pull={pull}
                edits={editsFor(task)}
                onEdits={(change) =>
                  setEdits((all) => ({
                    ...all,
                    [task.id]: {
                      ...(all[task.id] ?? editsOf(task)),
                      ...change,
                    },
                  }))
                }
                no={place === 0 && no ? no.label : undefined}
                onNo={() => go("later", no)}
                isRewriting={deck.isRewriting(task)}
                onThrow={onThrow}
                onLean={setLean}
              />
            ))}
          </AnimatePresence>
        </div>
        {front && (
          <DeckControls
            key={front.id}
            yes={yes}
            later={laterOf(front)}
            lean={lean}
            saying={sayingOf(front, editsFor(front))}
            isRewriting={deck.isRewriting(front)}
            onThrow={onThrow}
            onSay={(words) => {
              setWay("yes");
              const { ticked } = editsFor(front);
              // GAIA's new words replace the user's half-made ones.
              setEdits((all) => ({ ...all, [front.id]: editsOf(front) }));
              void deck.say(front, words, ticked);
            }}
          />
        )}
      </main>
    </LazyMotion>
  );
}
