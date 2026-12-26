import type { AskAction } from "@shared/api/generated";
import type { ReactNode } from "react";

import { FactList } from "@/features/tasks/components/asks/FactList";
import { OwnText } from "@/features/tasks/components/asks/OwnText";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { factsOf, writtenOf } from "@/features/tasks/model/actionModel";
import type { Rewrite } from "@/features/tasks/model/askModel.types";
import type { IsShared } from "@/features/tasks/model/ownParts";

/** What one action does: the facts of it, then the text it puts in front of somebody, or a way to say what to change. */
export function ActionDetails({
  action,
  hasHeading = false,
  words,
  onWords,
  onRewrite,
  onChange,
  isShared,
  afterChange,
}: {
  action: AskAction;
  /** Something above it already says who it goes to and what it is about. */
  hasHeading?: boolean;
  /** What it says once you changed it. */
  words?: string;
  onWords?: (words: string | undefined) => void;
  onRewrite?: Rewrite;
  /** Says yes with a change, for what has no text to change. */
  onChange?: AskAnswer["allowWithChange"];
  isShared?: IsShared;
  afterChange?: (said: string) => ReactNode;
}) {
  const { to, about } = action;
  const written = writtenOf(action);
  const facts = [
    ...(to && !hasHeading ? [{ label: "To", value: to }] : []),
    ...(to && about && !hasHeading ? [{ label: "About", value: about }] : []),
    ...factsOf(action),
  ];
  return (
    <div className="space-y-3">
      {facts.length > 0 && <FactList facts={facts} />}
      {written ? (
        <div
          className={facts.length > 0 ? "border-t border-line-strong pt-3" : ""}
        >
          <OwnText
            written={written}
            words={words}
            onWords={onWords}
            onRewrite={
              onRewrite &&
              ((now, change) => onRewrite(now, change, to ?? undefined))
            }
            isShared={isShared}
            afterChange={afterChange}
          />
        </div>
      ) : (
        onChange && (
          <MessageField
            label="Yes, but change something"
            onSend={(change) => onChange(action.id, change)}
          />
        )
      )}
    </div>
  );
}
