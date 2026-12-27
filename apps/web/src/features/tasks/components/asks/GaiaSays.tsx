"use client";

import { Spinner } from "@heroui/react";
import type { AskFact } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useState } from "react";

import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { StoryHeader } from "@/features/tasks/components/asks/StoryHeader";
import { StoryLine } from "@/features/tasks/components/asks/StoryLine";
import type { GaiaPart } from "@/features/tasks/model/askStory";
import { cn } from "@/lib/utils";

/** GAIA's part of an ask: what it says, then what it prepared, then what a yes sets off. */
export function GaiaSays({
  part: { line, at, did, isBusy, note, more },
  facts = [],
  after,
  isCompact = false,
  isFollowed = false,
  children,
}: {
  part: GaiaPart;
  facts?: AskFact[];
  /** What happens once you said yes. */
  after?: string | null;
  isCompact?: boolean;
  /** Something was said since. */
  isFollowed?: boolean;
  children: ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <StoryLine
        isCompact={isCompact}
        mark={<AppMark id="gaia" size={isCompact ? 24 : 32} />}
        isLast={!after && !isFollowed}
      >
        <StoryHeader
          who="GAIA"
          at={at}
          isCompact={isCompact}
          said={line && <CheckedText text={line} facts={facts} />}
          isOpen={isOpen}
          onToggle={() => setIsOpen(!isOpen)}
          more={
            more && (
              <div className={surfaceVariants({ tone: "panel" })}>
                <RichContentRenderer content={more} />
              </div>
            )
          }
        >
          {!line && (
            <span className="inline-flex items-center gap-2 text-ink-muted">
              {did}
              {isBusy && <Spinner size="sm" />}
            </span>
          )}
        </StoryHeader>
        {note && (
          <p dir="auto" className="mt-1 text-ink-body wrap-anywhere">
            <CheckedText text={note} facts={facts} />
          </p>
        )}
        <div className="mt-2 space-y-3 empty:hidden">{children}</div>
      </StoryLine>
      {after && (
        <StoryLine
          isLast
          isCompact={isCompact}
          mark={
            <span className="size-3 rounded-full border border-dashed border-ink-faint" />
          }
        >
          <p
            className={cn(
              "whitespace-pre-line text-ink-muted",
              !isCompact && "py-1",
            )}
          >
            {after}
          </p>
        </StoryLine>
      )}
    </>
  );
}
