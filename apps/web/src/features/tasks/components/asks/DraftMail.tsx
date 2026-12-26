import type { AskDraft, AskFact } from "@shared/api/generated";

import {
  type FactLine,
  FactList,
} from "@/features/tasks/components/asks/FactList";
import { OwnText } from "@/features/tasks/components/asks/OwnText";
import { ReplyPeople } from "@/features/tasks/components/asks/ReplyPeople";
import type { Rewrite } from "@/features/tasks/model/askModel.types";

/** A mail that is ready to go: who gets it and what about, then what it says. */
export function DraftMail({
  draft: { to, to_name: name, cc, subject, body, replies },
  facts,
  words,
  onWords,
  onRewrite,
}: {
  draft: AskDraft;
  facts: AskFact[];
  words?: string;
  onWords?: (words: string | undefined) => void;
  onRewrite?: Rewrite;
}) {
  const head: FactLine[] = [
    {
      label: "To",
      value:
        replies.length > 0 ? (
          <ReplyPeople replies={replies} />
        ) : (
          <>
            {name} <span className="text-ink-muted">{to.join(", ")}</span>
          </>
        ),
    },
    ...(cc.length > 0 ? [{ label: "Copy to", value: cc.join(", ") }] : []),
    { label: "Subject", value: subject },
  ];
  return (
    <div className="space-y-3">
      <FactList facts={head} />
      <div className="border-t border-line-strong pt-3">
        <OwnText
          written={body}
          words={words}
          onWords={onWords}
          onRewrite={
            onRewrite && ((now, change) => onRewrite(now, change, { to: name }))
          }
          facts={facts}
        />
      </div>
    </div>
  );
}
