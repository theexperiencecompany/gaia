import type { AskFact } from "@shared/api/generated";

import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import type { AskWords } from "@/features/tasks/model/askModel.types";

/** An ask as the title of its page or its card: what it is about, then what is asked. */
export function AskHeading({
  words: { about, happened, question },
  facts = [],
}: {
  words: AskWords;
  facts?: AskFact[];
}) {
  return (
    <>
      <span className="block text-ink-muted">
        <CheckedText text={about} facts={facts} />
      </span>
      {happened && (
        <>
          <CheckedText text={happened} facts={facts} />{" "}
        </>
      )}
      {question}
    </>
  );
}
