import type { InboxMail } from "@shared/api/generated";
import { format, isToday, parseISO } from "date-fns";

import { LinkButton } from "@/components/shared/LinkButton";

const cameAt = (iso: string) => {
  const at = parseISO(iso);
  return format(at, isToday(at) ? "h:mm a" : "MMM d");
};

/** One mail as a line that opens it in Gmail. */
export function InboxMailRow({ mail }: { mail: InboxMail }) {
  return (
    <li>
      <LinkButton
        href={mail.url}
        target="_blank"
        rel="noreferrer"
        title={`${mail.subject}\n${mail.snippet}`}
        size="sm"
        variant="quiet"
        fullWidth
        className="-mx-2 h-8 w-[calc(100%+1rem)] justify-start gap-2 text-sm font-normal"
      >
        <span className="max-w-2/5 shrink-0 truncate text-ink-body">
          {mail.from_name}
        </span>
        <span className="min-w-0 flex-1 truncate text-left text-ink-faint">
          {mail.subject || mail.snippet}
        </span>
        <span className="shrink-0 text-ink-faint">
          {cameAt(mail.received_at)}
        </span>
      </LinkButton>
    </li>
  );
}
