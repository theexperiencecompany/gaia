import { CategoryGaia } from "@/features/tasks/components/GaiaMark";
import type { TaskCategory } from "@/features/tasks/model/categoryLooks";

const SECTION_SIZE = 40;

/** A section's name and how many are in it. */
export function SectionHeading({
  id,
  title,
  count,
  category,
}: {
  id: string;
  title: string;
  count?: number;
  /** Whose GAIA stands beside it. */
  category?: TaskCategory;
}) {
  return (
    <h2
      id={`section-${id}`}
      className="flex shrink-0 items-center text-xl leading-7 font-medium text-ink"
    >
      {category && (
        <span className="mr-2.5">
          <CategoryGaia category={category} size={SECTION_SIZE} />
        </span>
      )}
      {title}
      {count !== undefined && (
        <span className="ml-2.5 font-normal tabular-nums text-ink-faint">
          {count}
        </span>
      )}
    </h2>
  );
}
