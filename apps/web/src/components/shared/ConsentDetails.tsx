import { Alert01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { truncateText } from "@shared/utils/formatters";

/** Longest detail shown: the asking side picks its own name, at any length. */
const MAX_VALUE_LENGTH = 64;

interface ConsentDetailsProps {
  /** What the asking side says about itself; a long value is cut. */
  details: { label: string; value: string }[];
  /** The GAIA account it would join, always shown whole. */
  accountEmail: string;
  warning: string;
}

/**
 * What a person is about to connect, and to which account, above the button that does it.
 * Values are plain text, each isolated so its writing direction cannot reorder the row.
 */
export function ConsentDetails({
  details,
  accountEmail,
  warning,
}: Readonly<ConsentDetailsProps>) {
  const rows = [
    ...details.map(({ label, value }) => ({
      label,
      value: truncateText(value, MAX_VALUE_LENGTH),
    })),
    { label: "GAIA account", value: accountEmail },
  ];
  return (
    <div className="flex flex-col gap-3 text-left text-sm">
      <dl
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className: "flex flex-col gap-2",
        })}
      >
        {rows.map(({ label, value }) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="shrink-0 text-ink-muted">{label}</dt>
            <dd className="min-w-0 break-words text-right font-medium text-ink">
              <bdi>{value}</bdi>
            </dd>
          </div>
        ))}
      </dl>
      <div className="flex items-start gap-2 rounded-xl bg-warning-soft px-3 py-2 text-warning">
        <Alert01Icon height={17} className="mt-0.5 shrink-0" />
        <p className="text-pretty">{warning}</p>
      </div>
    </div>
  );
}
