"use client";

import { Spinner } from "@heroui/react";
import { Clock01Icon, Tick02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { WordsAnswer } from "@/features/tasks/components/deck/WordsAnswer";
import { MessageField } from "@/features/tasks/components/MessageField";
import { NAME_A_PLACE } from "@/features/tasks/constants";
import { type CardDeck, useDeckCard } from "@/features/tasks/hooks/useDeckCard";
import { isLost } from "@/features/tasks/model/askButtons";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { Throw, Way } from "@/features/tasks/model/deckModel.types";
import { cn } from "@/lib/utils";

const SWELLS = "h-12 transition-transform duration-200";

/** The ways the front card can go, left to right as it is thrown, swelling when you lean it their way; and a line to GAIA. */
export function DeckControls({
  task,
  deck,
  lean,
  onThrow,
}: {
  task: AskingTask;
  deck: CardDeck;
  lean?: Way;
  onThrow: (way: Way, what?: Throw) => void;
}) {
  const { yes, needed, no, later, saying, isChanging, onSay } = useDeckCard(
    task,
    deck,
  );
  const main = yes?.label ?? needed;
  if (!main && saying)
    return (
      <WordsAnswer
        label={isLost(task) ? NAME_A_PLACE : "Type your answer"}
        send={isLost(task) ? "Look there" : "Answer"}
        other={no ?? later}
        onOther={() => onThrow("later", no ?? later)}
        onAnswer={onSay}
      />
    );
  return (
    <div className="shrink-0 space-y-3">
      <div className="flex items-center gap-2">
        {/* Three do not fit; a swipe still leaves it for later. */}
        {task.ask.mails.length === 0 && (
          <GaiaButton
            variant="default-soft"
            isDisabled={isChanging}
            onPress={() => onThrow("later", later)}
            className={cn(SWELLS, "shrink-0", lean === "later" && "scale-108")}
          >
            <Clock01Icon className="size-5" />
            {later.label}
          </GaiaButton>
        )}
        {no && (
          <GaiaButton
            variant="default-soft"
            isDisabled={isChanging}
            onPress={() => onThrow("later", no)}
            className="h-12 shrink-0"
          >
            {no.label}
          </GaiaButton>
        )}
        {main && (
          <GaiaButton
            variant="primary"
            isDisabled={isChanging || !yes}
            onPress={() => onThrow("yes", yes)}
            className={cn(
              SWELLS,
              "min-w-0 flex-1",
              lean === "yes" && yes && "scale-108",
            )}
          >
            <Tick02Icon className="size-5" />
            <span className="truncate">{main}</span>
          </GaiaButton>
        )}
      </div>
      {isChanging ? (
        <p
          role="status"
          className={surfaceVariants({
            pad: "none",
            className: "flex h-12 items-center gap-3 px-4 text-base text-ink",
          })}
        >
          <Spinner size="sm" />
          GAIA is making the change
        </p>
      ) : (
        saying && <MessageField label={saying} size="lg" onSend={onSay} />
      )}
    </div>
  );
}
