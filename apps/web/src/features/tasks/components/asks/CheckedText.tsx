import type { AskFact } from "@shared/api/generated";

import { FactMark } from "@/features/tasks/components/asks/FactMark";
import { cutAtFacts } from "@/features/tasks/model/askModel";

/** A sentence whose facts can each be checked. */
export function CheckedText({
  text,
  facts,
}: {
  text: string;
  facts: AskFact[];
}) {
  return cutAtFacts(text, facts).map((part) =>
    part.fact ? (
      <FactMark key={part.fact.text} text={part.text} fact={part.fact} />
    ) : (
      <span key={part.text}>{part.text}</span>
    ),
  );
}
