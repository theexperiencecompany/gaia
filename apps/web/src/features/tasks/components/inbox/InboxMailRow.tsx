import type { InboxMail } from "@shared/api/generated";
import { format, isToday, parseISO } from "date-fns";

import { LinkButton } from "@/components/shared/LinkButton";

const cameAt = (iso: string) => {
  const at = parseISO(iso);
  return format(at, isToday(at) ? "h:mm a" : "MMM d");
};

/** One mail, who sent it over what it is about; it opens in Gmail. */
export function InboxMailRow({ mail }: { mail: InboxMail }) {
  return (
    <li>
      <LinkButton
        href={mail.url}
        target="_blank"
        rel="noreferrer"
        title={`${mail.subject}\n${mail.snippet}`}
        size="sm"
        variant="row"
        inset="tight"
        fullWidth
        className="-mx-2 h-13 w-[calc(100%+1rem)] flex-col items-stretch justify-center gap-0 text-left text-sm leading-5 font-normal"
      >
        <span className="flex gap-3">
          <span className="min-w-0 flex-1 truncate text-ink">
            {mail.from_name}
          </span>
          <span className="shrink-0 tabular-nums text-ink-muted">
            {cameAt(mail.received_at)}
          </span>
        </span>
        <span className="truncate text-ink-muted">
          {mail.subject || mail.snippet}
        </span>
      </LinkButton>
    </li>
  );
}
