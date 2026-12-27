/** A section's name and how many are in it. */
export function SectionHeading({
  id,
  title,
  count,
}: {
  id: string;
  title: string;
  count?: number;
}) {
  return (
    <h2
      id={`section-${id}`}
      className="shrink-0 text-xl leading-7 font-medium text-ink"
    >
      {title}
      {count !== undefined && (
        <span className="ml-2.5 font-normal tabular-nums text-ink-faint">
          {count}
        </span>
      )}
    </h2>
  );
}
