"use client";

import { Comment01Icon } from "@icons";
import type { AskStep } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { Face } from "@/features/tasks/components/asks/Face";
import { Folded } from "@/features/tasks/components/asks/Folded";
import { MarkTile } from "@/features/tasks/components/asks/MarkTile";
import { StoryHeader } from "@/features/tasks/components/asks/StoryHeader";
import { StoryLine } from "@/features/tasks/components/asks/StoryLine";

/** What fits a glance is read whole without a press. */
const READ_WHOLE_CHARS = 180;

const whoOf = ({ by, name }: AskStep) => {
  if (by === "you") return "You";
  return by === "gaia" ? "GAIA" : (name ?? "Someone");
};

function StepMark({
  step,
  isFirst,
  size,
}: {
  step: AskStep;
  isFirst: boolean;
  size: number;
}) {
  if (step.app)
    return (
      <Face
        address={step.address}
        size={size}
        badge={<AppMark id={step.app} size={Math.round(size / 2)} />}
        fallback={<AppMark id={step.app} size={size} />}
      />
    );
  // What began it is worth a mark of its own; what came between is only passed.
  if (isFirst && step.by === "you")
    return (
      <MarkTile size={size}>
        <Comment01Icon />
      </MarkTile>
    );
  return <span className="size-2 rounded-full bg-ink-faint" />;
}

/** One thing that led to an ask: who, what they did and when. What began it is open; the rest opens on a press. */
export function StoryStep({
  step,
  isFirst,
  isLast = false,
  isCompact,
}: {
  step: AskStep;
  isFirst: boolean;
  /** Nothing comes after it. */
  isLast?: boolean;
  isCompact: boolean;
}) {
  const { text } = step;
  const isLong = (text?.length ?? 0) > READ_WHOLE_CHARS;
  // On a phone your own words would push what you have to decide off the screen.
  const isKnown = isCompact && step.by === "you";
  const [isOpen, setIsOpen] = useState(isFirst && !isLong && !isKnown);
  return (
    <StoryLine
      isCompact={isCompact}
      isLast={isLast}
      mark={
        <StepMark step={step} isFirst={isFirst} size={isCompact ? 24 : 32} />
      }
    >
      <StoryHeader
        who={whoOf(step)}
        at={step.at}
        isCompact={isCompact}
        isOpen={isOpen}
        onToggle={() => setIsOpen(!isOpen)}
        more={
          text && (
            <div className={surfaceVariants({ tone: "panel" })}>
              <Folded text={text}>
                {step.by === "gaia" ? (
                  <RichContentRenderer content={text} />
                ) : (
                  <p
                    dir="auto"
                    className="whitespace-pre-line text-ink-body wrap-anywhere"
                  >
                    {text}
                  </p>
                )}
              </Folded>
            </div>
          )
        }
      >
        <span className="text-ink-muted">
          {/* Its app's icon says that they wrote, and a phone has no room to say it twice. */}
          <span
            className={isCompact && step.app && isOpen ? "sr-only" : undefined}
          >
            {step.did}
          </span>
          {!isOpen && step.said && (
            <>
              {" “"}
              <bdi>{step.said}</bdi>”
            </>
          )}
        </span>
      </StoryHeader>
    </StoryLine>
  );
}
