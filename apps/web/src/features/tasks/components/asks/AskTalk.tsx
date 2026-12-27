import type { AskField, AskStep } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useEffect, useRef } from "react";

import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { ReadText } from "@/features/tasks/components/asks/ReadText";
import { StoryHeader } from "@/features/tasks/components/asks/StoryHeader";
import { StoryLine } from "@/features/tasks/components/asks/StoryLine";
import { MessageField } from "@/features/tasks/components/MessageField";
import { LOOKING_INTO_IT } from "@/features/tasks/constants";
import { isOneParagraph, plainText } from "@/features/tasks/model/plainText";

const DOT = <span className="size-2 rounded-full bg-ink-faint" />;

/** What you asked about a result or an ask and what GAIA answered, under it, each whole. */
export function AskTalk({
  talk = [],
  asking,
  field,
  onAsk,
  isCompact = false,
}: {
  talk?: AskStep[];
  /** What you just asked, while GAIA looks for the answer. */
  asking?: string;
  /** What words are for here; unset where that has a place of its own. */
  field?: AskField | null;
  onAsk?: (words: string) => Promise<boolean>;
  isCompact?: boolean;
}) {
  const end = useRef<HTMLLIElement>(null);
  const count = talk.length + (asking ? 1 : 0);
  const seen = useRef(count);
  useEffect(() => {
    // What you just asked, and its answer, can be below what is in sight; what was there before is not news.
    if (count !== seen.current)
      end.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    seen.current = count;
  }, [count]);
  const said = (words: string, at?: string | null) => (
    <StoryLine key={`you:${at}`} isCompact={isCompact} mark={DOT}>
      <StoryHeader who="You" at={at} isCompact={isCompact}>
        <span className="text-ink-body">{words}</span>
      </StoryHeader>
    </StoryLine>
  );
  return (
    <>
      {talk.map(({ by, did, text, at }) => {
        const words = text ?? did;
        if (by === "you") return said(words, at);
        const isLine = isOneParagraph(words);
        return (
          <GaiaSays
            key={`gaia:${at}`}
            isCompact={isCompact}
            part={{ line: isLine ? plainText(words) : undefined, did: "", at }}
          >
            {!isLine && (
              <div className={surfaceVariants()}>
                <ReadText content={words} />
              </div>
            )}
          </GaiaSays>
        );
      })}
      {asking && (
        <>
          {said(asking)}
          <GaiaSays
            isCompact={isCompact}
            part={{ did: LOOKING_INTO_IT, isBusy: true }}
          >
            {null}
          </GaiaSays>
        </>
      )}
      {field && onAsk && !asking && (
        <li className={isCompact ? "pt-3 pl-9" : "pt-4 pl-12"}>
          <MessageField label={field.label} size="lg" onSend={onAsk} />
        </li>
      )}
      <li ref={end} aria-hidden className="scroll-mb-24" />
    </>
  );
}
