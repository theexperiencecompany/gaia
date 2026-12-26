import type { ReactNode } from "react";

import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import type { TaskCategory } from "@/features/tasks/model/categoryLooks";

/** A heading, then its rows: the page's only structure. */
export default function TaskSection({
  id,
  title,
  count,
  category,
  action,
  children,
}: {
  id: string;
  title: string;
  count?: number;
  category?: TaskCategory;
  /** Quiet control at the far end of the heading line. */
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={`section-${id}`}>
      <header className="flex items-center justify-between px-2 pb-2">
        <SectionHeading
          id={id}
          title={title}
          count={count}
          category={category}
        />
        {action}
      </header>
      {children}
    </section>
  );
}
