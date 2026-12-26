import { Chip } from "@heroui/react";

interface PricingCardHeaderProps {
  title: string;
  description?: string;
  isCurrentPlan: boolean;
}

/** Plan name, current-plan badge and description. */
export function PricingCardHeader({
  title,
  description,
  isCurrentPlan,
}: Readonly<PricingCardHeaderProps>) {
  return (
    <div className="flex flex-col gap-1.5 p-6 pb-4">
      {/* Reserve the same vertical space on both cards for the label row */}
      <div className="flex min-h-5 items-center gap-2">
        <span className="text-2xl font-semibold">{title}</span>
        {isCurrentPlan && (
          <Chip className="text-xs" color="success" variant="soft">
            Current Plan
          </Chip>
        )}
      </div>

      {/* Description — always reserve two lines to keep cards aligned */}
      <p className="line-clamp-2 min-h-[2lh] text-sm font-light leading-relaxed text-ink-muted">
        {description ?? "\u00A0"}
      </p>
    </div>
  );
}
