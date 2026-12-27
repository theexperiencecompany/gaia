"use client";

import { Spinner } from "@heroui/react";
import { Clock01Icon, CreditCardIcon, Tick02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LaterTimes } from "@/features/tasks/components/asks/LaterTimes";
import { WordsAnswer } from "@/features/tasks/components/deck/WordsAnswer";
import { MessageField } from "@/features/tasks/components/MessageField";
import { type CardDeck, useDeckCard } from "@/features/tasks/hooks/useDeckCard";
import { addressReaderOf } from "@/features/tasks/model/addressModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { laterAt } from "@/features/tasks/model/deckModel";
import type { Throw, Way } from "@/features/tasks/model/deckModel.types";
import { cn } from "@/lib/utils";

const SWELLS = "h-12 transition-transform duration-200";
/** A longer no than this leaves no room for a third button; a swipe still leaves the card for later. */
const SHORT_NO_CHARS = 12;

/** The ways the front card can go, left to right as it is thrown, swelling when you lean it their way; and a line to GAIA. */
export function DeckControls({
  task,
  deck,
  lean,
  onThrow,
  isChoosing = false,
  onCancel,
}: {
  task: AskingTask;
  deck: CardDeck;
  lean?: Way;
  onThrow: (way: Way, what?: Throw) => void;
  /** It is being left for later, and the times to choose from are open. */
  isChoosing?: boolean;
  onCancel?: () => void;
}) {
  const { yes, no, later, saying, isChanging, onSay } = useDeckCard(task, deck);
  if (isChoosing)
    return (
      <div className="shrink-0 space-y-3">
        <div className={surfaceVariants({ tone: "raised", pad: "none" })}>
          <LaterTimes
            later={{
              times: task.ask.ways.later,
              onPick: (time) => onThrow("later", laterAt(time)),
            }}
          />
        </div>
        <GaiaButton
          fullWidth
          variant="default-soft"
          onPress={onCancel}
          className="h-12"
        >
          Cancel
        </GaiaButton>
      </div>
    );
  if (!yes && saying)
    return (
      <WordsAnswer
        label={saying}
        send={task.ask.ways.field?.send ?? "Send"}
        other={no ?? later}
        isLater={!no}
        read={addressReaderOf(task.ask)}
        onOther={() => onThrow("later", no ?? later)}
        onAnswer={onSay}
      />
    );
  const isRoomy = !no || no.label.length <= SHORT_NO_CHARS;
  return (
    <div className="shrink-0 space-y-3">
      <div className="flex items-center gap-2">
        {isRoomy && (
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
        {yes && (
          <GaiaButton
            variant="primary"
            isDisabled={!yes.isReady}
            onPress={() => onThrow("yes", yes)}
            className={cn(
              SWELLS,
              "min-w-0 flex-1",
              lean === "yes" && yes.isReady && "scale-108",
            )}
          >
            {task.ask.actions.some(({ cost }) => cost) ? (
              <CreditCardIcon className="size-5" />
            ) : (
              <Tick02Icon className="size-5" />
            )}
            <span title={yes.label} className="truncate">
              {yes.label}
            </span>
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
        saying && (
          <MessageField
            label={saying}
            size="lg"
            read={addressReaderOf(task.ask)}
            onSend={onSay}
          />
        )
      )}
    </div>
  );
}
