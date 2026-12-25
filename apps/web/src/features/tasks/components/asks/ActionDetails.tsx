import type { ApprovalDetail } from "@shared/api/generated";

/** What one action does, in labelled lines: who it goes to, what it says. */
export function ActionDetails({ details }: { details: ApprovalDetail[] }) {
  if (details.length === 0) return null;
  return (
    <dl className="grid max-h-96 grid-cols-[auto_1fr] gap-x-4 gap-y-1 overflow-y-auto">
      {details.map((detail) => (
        <div key={detail.label} className="contents">
          <dt className="text-ink-muted">{detail.label}</dt>
          <dd
            dir="auto"
            className="whitespace-pre-line text-ink [overflow-wrap:anywhere]"
          >
            {detail.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
