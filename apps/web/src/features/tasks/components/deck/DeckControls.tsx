"use client";

import { Spinner } from "@heroui/react";
import { Cancel01Icon, Tick02Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { Throw, Way } from "@/features/tasks/model/deckModel";
import { cn } from "@/lib/utils";

const ROUND = "size-14 min-w-14 shrink-0 transition-transform duration-200";

/** The two ways a card can go, as buttons that swell when you lean it their way, and a line to GAIA. */
export function DeckControls({
  yes,
  later,
  lean,
  saying,
  isRewriting,
  onThrow,
  onSay,
}: {
  /** Unset while the card still needs words or a pick. */
  yes?: Throw;
  later: Throw;
  lean?: Way;
  /** What words to GAIA are for; unset where the card takes none. */
  saying?: string;
  isRewriting: boolean;
  onThrow: (way: Way) => void;
  onSay: (words: string) => void;
}) {
  return (
    <div className="shrink-0 space-y-4">
      <div className="flex items-center gap-3">
        <GaiaButton
          isIconOnly
          shape="pill"
          variant="default-solid"
          aria-label={later.label}
          isDisabled={isRewriting}
          onPress={() => onThrow("later")}
          className={cn(ROUND, lean === "later" && "scale-115")}
        >
          <Cancel01Icon className="size-6" />
        </GaiaButton>
        <p className="flex min-w-0 flex-1 items-center justify-between gap-6 text-base leading-5">
          <span
            className={cn(
              "shrink-0 transition-colors duration-200",
              lean === "later" ? "text-ink" : "text-ink-faint",
            )}
          >
            {later.label}
          </span>
          <span
            className={cn(
              "text-right text-balance transition-colors duration-200",
              lean === "later" ? "text-ink-faint" : "text-ink",
            )}
          >
            {yes?.label}
          </span>
        </p>
        <GaiaButton
          isIconOnly
          shape="pill"
          variant="primary"
          aria-label={yes?.label ?? "Yes"}
          isDisabled={isRewriting || !yes}
          onPress={() => onThrow("yes")}
          className={cn(ROUND, lean === "yes" && yes && "scale-115")}
        >
          <Tick02Icon className="size-6" />
        </GaiaButton>
      </div>
      {isRewriting ? (
        <p
          role="status"
          className="flex h-12 items-center gap-3 rounded-full bg-card px-4 text-base text-ink"
        >
          <Spinner size="sm" />
          Writing it again
        </p>
      ) : (
        saying && <MessageField label={saying} size="lg" onSend={onSay} />
      )}
    </div>
  );
}
