"use client";

import { Spinner } from "@heroui/react";
import type { AskFact } from "@shared/api/generated";
import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { DraftField } from "@/features/tasks/components/asks/DraftField";
import { ReviewedText } from "@/features/tasks/components/asks/ReviewedText";
import { MessageField } from "@/features/tasks/components/MessageField";
import { ASK_OR_CHANGE } from "@/features/tasks/constants";
import type { IsShared } from "@/features/tasks/model/ownParts";
import { cn } from "@/lib/utils";

/** A text GAIA wrote that goes out on your yes: write in it yourself, or say what to change and read it again. */
export function OwnText({
  written,
  words,
  onWords,
  onRewrite,
  facts = [],
  isShared,
  afterChange,
  files,
}: {
  /** As GAIA wrote it. */
  written: string;
  /** As it stands once you changed it. */
  words?: string;
  /** Unset where it can only be read. */
  onWords?: (words: string | undefined) => void;
  /** Has GAIA change it; unset where GAIA is told in another way. */
  onRewrite?: (now: string, change: string) => Promise<string | null>;
  facts?: AskFact[];
  /** What the texts beside it say too. */
  isShared?: IsShared;
  /** What to do next with a change GAIA made, by what you asked for. */
  afterChange?: (said: string) => ReactNode;
  /** What goes along with it, under the ways to change the text. */
  files?: ReactNode;
}) {
  const [isEditing, setIsEditing] = useState(false);
  const [isRewriting, setIsRewriting] = useState(false);
  const [hasFailed, setHasFailed] = useState(false);
  /** The last change you asked GAIA for, while it stands. */
  const [asked, setAsked] = useState<string>();
  const now = words ?? written;

  const change = async (said: string): Promise<boolean> => {
    if (!onRewrite) return false;
    setHasFailed(false);
    setIsRewriting(true);
    try {
      const changed = await onRewrite(now, said);
      if (changed === null) return true;
      onWords?.(changed);
      setAsked(said);
      return true;
    } catch {
      setHasFailed(true);
      return false;
    } finally {
      setIsRewriting(false);
    }
  };
  const write = (changed: string) =>
    onWords?.(changed === written ? undefined : changed);
  const undo = () => {
    onWords?.(undefined);
    setAsked(undefined);
    setHasFailed(false);
  };

  return (
    <div className="space-y-3">
      <div
        aria-busy={isRewriting}
        className={cn(
          "transition-opacity duration-200",
          isRewriting && "animate-pulse opacity-60 motion-reduce:animate-none",
        )}
      >
        {isEditing && onWords ? (
          <DraftField
            words={now}
            onChange={write}
            onDone={() => setIsEditing(false)}
          />
        ) : (
          <p dir="auto" className="whitespace-pre-line text-ink wrap-anywhere">
            <ReviewedText
              text={now}
              before={words === undefined ? undefined : written}
              facts={facts}
              isShared={isShared}
            />
          </p>
        )}
      </div>
      {onWords && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-end gap-2">
            {onRewrite && !isEditing && (
              <div className="relative min-w-[min(100%,15rem)] flex-1">
                <div
                  inert={isRewriting}
                  className={cn(isRewriting && "invisible")}
                >
                  <MessageField label={ASK_OR_CHANGE} onSend={change} />
                </div>
                {isRewriting && (
                  <p
                    role="status"
                    className="absolute inset-0 flex items-center gap-2.5 text-sm text-ink-body"
                  >
                    <Spinner size="sm" />
                    GAIA is changing it
                  </p>
                )}
              </div>
            )}
            <GaiaButton
              variant="default-soft"
              isDisabled={isRewriting}
              onPress={() => setIsEditing(!isEditing)}
              className="h-10 text-sm"
            >
              {isEditing ? "Done" : "Edit"}
            </GaiaButton>
          </div>
          {hasFailed && (
            <p role="alert" className="text-sm leading-5 text-warning">
              That change didn't work. The text is as it was, so try again.
            </p>
          )}
          {words !== undefined && !isRewriting && !isEditing && (
            <div className="flex flex-wrap items-center gap-2">
              {asked && afterChange?.(asked)}
              <GaiaButton
                size="sm"
                variant="raised-ghost"
                tone="body"
                onPress={undo}
                className="text-sm"
              >
                Undo changes
              </GaiaButton>
            </div>
          )}
        </div>
      )}
      {files}
    </div>
  );
}
