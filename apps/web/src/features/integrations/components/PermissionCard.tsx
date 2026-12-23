import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

interface PermissionCardProps {
  title: string;
  description: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}

/**
 * The settings surface, borrowed: a titled card whose heading and one-line
 * explanation sit outside it, so the card holds only the controls. Both halves
 * of the modal use it, which is what makes them read as two decisions rather
 * than one long form.
 */
export const PermissionCard = ({
  title,
  description,
  action,
  children,
  className,
}: PermissionCardProps) => (
  <section>
    <div className="mb-1 flex items-center justify-between gap-3">
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      {action}
    </div>
    <p className="mb-2 text-xs text-ink-faint">{description}</p>
    <div className={surfaceVariants({ tone: "panel", size: "sm", className })}>
      {children}
    </div>
  </section>
);
