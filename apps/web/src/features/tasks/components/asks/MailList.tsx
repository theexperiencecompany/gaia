"use client";

import { Cancel01Icon, Tick02Icon } from "@icons";
import type { AskSentMail } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LostGroups } from "@/features/tasks/components/asks/LostGroups";
import { mailsBy } from "@/features/tasks/model/actionModel";
import { shortTime } from "@/features/tasks/model/askTime";
import { cn } from "@/lib/utils";

/** A mail that reached nobody: to whom and why, over what can be done about it. */
function LostMail({
  mail: { name, to, trouble },
  isSaid,
  children,
}: {
  mail: AskSentMail;
  /** What stands over the list has said whose it is and why. */
  isSaid: boolean;
  children?: ReactNode;
}) {
  if (isSaid && children)
    return (
      <li className={surfaceVariants({ className: "space-y-3" })}>
        {children}
      </li>
    );
  return (
    <li className={surfaceVariants({ className: "space-y-3" })}>
      <div className="flex items-start gap-3">
        <Cancel01Icon className="mt-0.5 size-5 shrink-0 text-danger" />
        <p dir="auto" className="min-w-0 flex-1 wrap-anywhere">
          <span className="mr-2 font-medium text-ink">{name ?? to}</span>{" "}
          <span className="text-ink-muted">{trouble}</span>
        </p>
      </div>
      {children && <div className="space-y-3 pl-8">{children}</div>}
    </li>
  );
}

/** Lost ones past this are told by why, and arrived ones past it wait behind a line. */
const SHOWN_EACH = 5;

/** One that somebody has, and when it went out. */
function ArrivedMail({ mail: { name, to, sent_at } }: { mail: AskSentMail }) {
  return (
    <li className={surfaceVariants({ className: "flex items-center gap-3" })}>
      <Tick02Icon className="size-5 shrink-0 text-success" />
      <span
        dir="auto"
        title={to}
        className={cn("min-w-0 truncate text-ink", name && "font-medium")}
      >
        {name ?? to}
      </span>
      {sent_at && (
        <span className="ml-auto shrink-0 text-sm text-ink-muted tabular-nums">
          {`Sent ${shortTime(sent_at)}`}
        </span>
      )}
    </li>
  );
}

/** Every mail you said yes to when some of them reached nobody: those first, then when each of the others went out. */
export function MailList({
  mails,
  isLostOnly = false,
  aboutLost,
  afterLost,
}: {
  mails: AskSentMail[];
  /** Where there is room for what needs you and no more. */
  isLostOnly?: boolean;
  /** What stands under a mail that reached nobody. */
  aboutLost: (mail: AskSentMail) => ReactNode;
  /** What is for all of those together. */
  afterLost?: ReactNode;
}) {
  const [isAll, setIsAll] = useState(false);
  const { lost, arrived } = mailsBy(mails);
  const isMany = arrived.length > SHOWN_EACH;
  return (
    <ul aria-label="The emails" className="space-y-2">
      {lost.length > SHOWN_EACH ? (
        <LostGroups mails={lost} />
      ) : (
        lost.map((mail) => (
          <LostMail
            key={mail.id}
            mail={mail}
            isSaid={isLostOnly && lost.length === 1}
          >
            {aboutLost(mail)}
          </LostMail>
        ))
      )}
      {afterLost && <li>{afterLost}</li>}
      {!isLostOnly &&
        (isAll || !isMany) &&
        arrived.map((mail) => <ArrivedMail key={mail.id} mail={mail} />)}
      {!isLostOnly && isMany && !isAll && (
        <li>
          <GaiaButton
            fullWidth
            variant="default-soft"
            onPress={() => setIsAll(true)}
            className="text-sm"
          >
            Show the {arrived.length} that went out
          </GaiaButton>
        </li>
      )}
    </ul>
  );
}
