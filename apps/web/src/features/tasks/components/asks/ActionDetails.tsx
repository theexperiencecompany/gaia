import type { AskAction } from "@shared/api/generated";
import type { ReactNode } from "react";

import { CostFacts } from "@/features/tasks/components/asks/CostFacts";
import { Face } from "@/features/tasks/components/asks/Face";
import { FactList } from "@/features/tasks/components/asks/FactList";
import { AskFiles } from "@/features/tasks/components/asks/files/AskFiles";
import { OwnText } from "@/features/tasks/components/asks/OwnText";
import { useAskFilesScope } from "@/features/tasks/hooks/useAskFiles";
import { factsOf, writtenOf } from "@/features/tasks/model/actionModel";
import type { Rewrite } from "@/features/tasks/model/askModel.types";
import type { IsShared } from "@/features/tasks/model/ownParts";

/** Names what goes along at the top, since the files themselves can be further down. */
const inShort = ([first, ...rest]: AskAction["files"]) =>
  rest.length > 0 ? `${first.name} and ${rest.length} more` : first.name;

/** What one action does: the facts of it, then the text it puts in front of somebody, or a way to say what to change. */
export function ActionDetails({
  action,
  hasHeading = false,
  words,
  onWords,
  onRewrite,
  instead,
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
  /** Says what to do in its place, for what has no text to change. */
  instead?: ReactNode;
  isShared?: IsShared;
  afterChange?: (said: string) => ReactNode;
}) {
  const { to, about, cost } = action;
  const written = writtenOf(action);
  const { edits } = useAskFilesScope();
  const files = action.files.filter(({ id }) => !edits?.isOut(id));
  const cards = <AskFiles files={action.files} />;
  const facts = [
    ...(to && !hasHeading
      ? [
          {
            label: "To",
            value: (
              <span className="inline-flex items-center gap-1.5 align-bottom">
                <Face address={to} size={20} />
                {to}
              </span>
            ),
          },
        ]
      : []),
    ...(to && about && !hasHeading ? [{ label: "About", value: about }] : []),
    ...factsOf(action),
    // A row in a list names them itself.
    ...(written && files.length > 0 && !hasHeading
      ? [{ label: files.length > 1 ? "Files" : "File", value: inShort(files) }]
      : []),
  ];
  return (
    <div className="space-y-3">
      {cost && <CostFacts cost={cost} />}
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
              ((now, change) =>
                onRewrite(now, change, {
                  to: to ?? undefined,
                  approvalIds: [action.id],
                }))
            }
            isShared={isShared}
            afterChange={afterChange}
            files={cards}
          />
        </div>
      ) : (
        <>
          {cards}
          {instead}
        </>
      )}
    </div>
  );
}
