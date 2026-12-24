import { Separator } from "@heroui/react";
import type { ReactNode } from "react";

import { separatorVariants } from "@/components/shared/controlVariants";
import { cn } from "@/lib/utils";

/** A heading over a hairline, then its rows: the page's only structure. */
export default function TaskSection({
  id,
  title,
  count,
  description,
  urgent = false,
  action,
  children,
}: {
  id: string;
  title: string;
  count?: number;
  /** One line under the heading, for a section that needs introducing. */
  description?: string;
  /** The one section that asks for attention: its count becomes an amber badge. */
  urgent?: boolean;
  /** Quiet control at the far end of the heading line. */
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={`section-${id}`}>
      <header className="px-2">
        <div className="flex h-7 items-center gap-2">
          <h2
            id={`section-${id}`}
            className="text-[13px] font-medium text-ink-muted"
          >
            {title}
          </h2>
          {count !== undefined && (
            <span
              className={cn(
                "text-[13px] tabular-nums",
                urgent
                  ? "rounded-full bg-warning-soft px-1.5 font-medium text-warning"
                  : "text-ink-faint",
              )}
            >
              {count}
            </span>
          )}
          {action && <div className="ml-auto">{action}</div>}
        </div>
        {description && (
          <p className="mt-0.5 text-[13px] text-ink-muted">{description}</p>
        )}
      </header>
      <Separator
        className={separatorVariants({
          surface: "page",
          className: "mt-2 mb-1",
        })}
      />
      {children}
    </section>
  );
}
