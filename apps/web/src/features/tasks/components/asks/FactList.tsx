import type { ReactNode } from "react";

export interface FactLine {
  label: string;
  value: ReactNode;
}

/** What there is to know of something at a glance, each line under its own name. */
export function FactList({ facts }: { facts: FactLine[] }) {
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1.5 @max-xs:grid-cols-1 @max-xs:gap-y-0">
      {facts.map(({ label, value }) => (
        <div key={label} className="contents">
          <dt className="text-ink-muted">{label}</dt>
          <dd
            dir="auto"
            className="text-left text-ink wrap-anywhere @max-xs:pb-1.5"
          >
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
