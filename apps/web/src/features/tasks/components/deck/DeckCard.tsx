"use client";

import {
  animate,
  type MotionValue,
  type PanInfo,
  useDragControls,
  useMotionValue,
  useReducedMotion,
  useTransform,
} from "motion/react";
import * as m from "motion/react-m";
import type { PointerEvent } from "react";

import { DeckCardBody } from "@/features/tasks/components/deck/DeckCardBody";
import type { Deck } from "@/features/tasks/hooks/useDeck";
import { useDeckCard } from "@/features/tasks/hooks/useDeckCard";
import { useDepth } from "@/features/tasks/hooks/useDepth";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { Throw, Way } from "@/features/tasks/model/deckModel.types";

const THROW_PX = 110;
const THROW_SPEED = 550;
/** Past this the buttons say which way the card is going. */
const LEAN_PX = 36;
const EASE_OUT = [0.16, 1, 0.3, 1] as const;
/** Wider than the page, so a thrown card leaves it. */
const AWAY_PX = 560;

const VARIANTS = {
  here: { x: 0, opacity: 1 },
  waiting: { x: 0, opacity: 0 },
  out: (way: Way) => ({ x: way === "yes" ? AWAY_PX : -AWAY_PX }),
  faded: { opacity: 0 },
};

const leaning = (x: number): Way | undefined => {
  if (Math.abs(x) <= LEAN_PX) return undefined;
  return x > 0 ? "yes" : "later";
};

/** One ask as a card you can throw: right does it, left leaves it for later. */
export function DeckCard({
  task,
  place,
  layer,
  pull,
  deck,
  onThrow,
  onLean,
}: {
  task: AskingTask;
  /** 0 is in front. */
  place: number;
  /** Higher sits in front. */
  layer: number;
  /** How far the front card is pulled, from 0 to 1. */
  pull: MotionValue<number>;
  deck: Deck;
  /** False when the card stays: it still needs something first. */
  onThrow: (way: Way, what?: Throw) => boolean;
  onLean: (way?: Way) => void;
}) {
  const card = useDeckCard(task, deck);
  const isStill = useReducedMotion() ?? false;
  const isFront = place === 0;
  const depth = useDepth(place, pull);
  const scale = useTransform(depth, (back) => 1 - back * 0.05);
  const y = useTransform(depth, (back) => back * 13);
  const shade = useTransform(depth, (back) => Math.min(back * 0.25, 0.6));
  const x = useMotionValue(0);
  const rotate = useTransform(
    x,
    [-AWAY_PX, AWAY_PX],
    isStill ? [0, 0] : [-14, 14],
  );
  const controls = useDragControls();

  const startDrag = (event: PointerEvent) => {
    // Words and choices are for touching, not for throwing.
    const target = event.target as Element;
    if (!target.closest("textarea, input, label, button, a"))
      controls.start(event);
  };
  const endDrag = (_: unknown, { offset, velocity }: PanInfo) => {
    onLean(undefined);
    const isYes = offset.x > THROW_PX || velocity.x > THROW_SPEED;
    const isLater = offset.x < -THROW_PX || velocity.x < -THROW_SPEED;
    const isGone =
      !card.isChanging &&
      ((isYes && onThrow("yes", card.yes)) ||
        (isLater && onThrow("later", card.later)));
    if (!isGone) animate(pull, 0, { duration: 0.3, ease: EASE_OUT });
  };

  return (
    <m.article
      aria-label={task.ask.prompt}
      inert={!isFront}
      drag={isFront ? "x" : false}
      dragListener={false}
      dragControls={controls}
      dragDirectionLock
      dragConstraints={{ left: 0, right: 0 }}
      dragElastic={0.85}
      onPointerDown={startDrag}
      onDrag={(_, { offset }) => {
        pull.set(Math.min(Math.abs(offset.x) / THROW_PX, 1));
        onLean(leaning(offset.x));
      }}
      onDragEnd={endDrag}
      style={{
        x,
        y,
        scale,
        rotate,
        zIndex: layer,
        transformOrigin: "50% 110%",
      }}
      // One that comes back returns from where the last one went.
      custom={deck.way}
      variants={VARIANTS}
      initial={isFront && !isStill ? "out" : "waiting"}
      animate="here"
      exit={isStill ? "faded" : "out"}
      transition={{ duration: 0.45, ease: EASE_OUT }}
      className="absolute inset-0 touch-pan-y overflow-hidden rounded-3xl bg-panel select-none [&_textarea]:select-text"
    >
      <DeckCardBody
        task={task}
        card={card}
        // With only words to say yes in, the foot of the card has no room for a no.
        onLeaveOut={
          card.no && !card.yes ? () => onThrow("later", card.no) : undefined
        }
      />
      <m.span
        aria-hidden
        className="pointer-events-none absolute inset-0 bg-page"
        style={{ opacity: shade }}
      />
    </m.article>
  );
}
