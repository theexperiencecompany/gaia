"use client";

import { ArrowExpand01Icon } from "@icons";
import { briefPath, type FoldedBriefSummary } from "@shared/cards/brief";
import { surfaceVariants } from "@shared/cards/surface";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { LetterModal, LetterSheet } from "@/components/shared/LetterModal";
import { LinkButton } from "@/components/shared/LinkButton";
import { LoadError } from "@/components/shared/LoadError";
import { LETTER_CONTROL_PROPS } from "@/components/shared/letterControlProps";
import { clientLazy } from "@/lib/clientLazy";
import { briefingQuery } from "../api/briefingApi";
import { type BriefTriggerState, useOpenBrief } from "../hooks/useOpenBrief";
import { BRIEF_LETTER_WIDTH } from "../letterTokens";
import { EditionUnfold } from "./EditionUnfold";

// Keep Streamdown/remark/rehype (~120 KB gz) out of /briefings until a user
// actually unfolds a text-fallback brief.
const BriefingEdition = clientLazy(() =>
  import("./BriefingEdition").then((m) => ({ default: m.BriefingEdition })),
);
const BriefingText = clientLazy(() =>
  import("./BriefingEdition").then((m) => ({ default: m.BriefingText })),
);

export interface BriefingFoldProps {
  briefingId: string;
  brief: FoldedBriefSummary;
  /** Draws the folded brief: a FoldedBriefCard, the chat's BriefLetter, a postmark's stamp. */
  children: (trigger: BriefTriggerState) => ReactNode;
}

/** A folded brief; pressing it unfolds the edition (or its text) above the page. */
export function BriefingFold({
  briefingId,
  brief,
  children,
}: Readonly<BriefingFoldProps>) {
  const { trigger, opened, origin, isOpen, close, retry, settle } =
    useOpenBrief(brief, briefingId);
  const [hasOpened, setHasOpened] = useState(isOpen);
  if (isOpen && !hasOpened) setHasOpened(true);
  // The unfolding edition is a picture; a screen reader reads the letter's text, fetched alongside it.
  const { data: stored } = useQuery({
    ...briefingQuery(briefingId),
    enabled: opened?.kind === "edition",
  });
  const { headline } = brief;
  const fullBrief =
    opened && opened.kind !== "missing" ? briefPath(briefingId) : null;

  let letterBody: ReactNode;
  if (opened?.kind === "text") {
    letterBody = (
      <BriefingEdition
        payload={opened.briefing.payload}
        leftOut={opened.briefing.left_out}
      />
    );
  } else if (opened?.kind === "failed") {
    letterBody = (
      <LoadError
        className="bg-card"
        title="Couldn't load this brief"
        description="It's still in your briefings. This letter just couldn't reach it."
        onRetry={retry}
      />
    );
  } else {
    letterBody = (
      <p
        className={surfaceVariants({
          className: "text-sm text-ink-muted",
        })}
      >
        This brief isn&apos;t available anymore.
      </p>
    );
  }

  return (
    <>
      {children(trigger)}

      {hasOpened && (
        <LetterModal
          isOpen={isOpen}
          onClose={close}
          ariaLabel={headline}
          presentation="floating"
          actions={
            fullBrief && (
              <LinkButton
                {...LETTER_CONTROL_PROPS}
                href={fullBrief}
                className="font-medium"
              >
                <ArrowExpand01Icon className="size-4" />
                Open full brief
              </LinkButton>
            )
          }
        >
          {opened?.kind === "edition" ? (
            <>
              <EditionUnfold
                edition={opened.edition}
                alt={headline}
                origin={origin}
                onFolded={settle}
              />
              {stored && (
                <div className="sr-only">
                  <BriefingText
                    payload={stored.payload}
                    uncomposed={stored.left_out.uncomposed}
                  />
                </div>
              )}
            </>
          ) : (
            <LetterSheet style={{ width: BRIEF_LETTER_WIDTH }} isLifted>
              {letterBody}
            </LetterSheet>
          )}
        </LetterModal>
      )}
    </>
  );
}
