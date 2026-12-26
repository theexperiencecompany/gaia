import type { AskSentMail, MailFate } from "@shared/api/generated";

import { MetaChip } from "@/features/tasks/components/MetaChip";
import { mailsBy } from "@/features/tasks/model/actionModel";

const LOST: { fate: MailFate; said: string }[] = [
  { fate: "returned", said: "came back" },
  { fate: "refused", said: "not sent" },
  { fate: "unsure", said: "maybe not sent" },
];

/** How many of the mails you said yes to went out, came back, or were never sent. */
export function MailCounts({ mails }: { mails: AskSentMail[] }) {
  const { arrived } = mailsBy(mails);
  return (
    <>
      {arrived.length > 0 && (
        <MetaChip tone="success">{arrived.length} sent</MetaChip>
      )}
      {LOST.map(({ fate, said }) => {
        const count = mails.filter((mail) => mail.fate === fate).length;
        return (
          count > 0 && (
            <MetaChip key={fate} tone="danger">
              {count} {said}
            </MetaChip>
          )
        );
      })}
    </>
  );
}
