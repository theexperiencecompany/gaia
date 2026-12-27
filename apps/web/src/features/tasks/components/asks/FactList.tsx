import type { ReactNode } from "react";

export interface FactLine {
  label: string;
  value: ReactNode;
}

/** What there is to know of something at a glance, each line under its own name. */
export function FactList({ facts }: { facts: FactLine[] }) {
  return (
    // Too narrow for two columns, a value follows its name on the same line.
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1.5 @max-xs:block @max-xs:space-y-1">
      {facts.map(({ label, value }) => (
        <div key={label} className="contents @max-xs:block">
          <dt className="text-ink-muted @max-xs:mr-2 @max-xs:inline">
            {label}
          </dt>
          <dd
            dir="auto"
            className="text-left text-ink wrap-anywhere @max-xs:inline"
          >
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
