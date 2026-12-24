import { Tick02Icon } from "@icons";
import { PlanFeature } from "@/features/pricing/components/PlanFeature";

interface PricingCardFeaturesProps {
  features?: string[];
  featuresHeading?: string;
  isPro: boolean;
}

/** Ticked feature list — flex-1 so both cards fill remaining height equally. */
export function PricingCardFeatures({
  features,
  featuresHeading,
  isPro,
}: Readonly<PricingCardFeaturesProps>) {
  return (
    <div className="flex flex-1 flex-col gap-2.5 px-6 pt-2 pb-5">
      {!!featuresHeading && (
        <span className="mb-1 text-sm font-medium text-ink-faint">
          {featuresHeading}
        </span>
      )}
      {!!features &&
        features.map((feature) => (
          <div
            key={feature}
            className="flex items-start gap-3 text-sm font-light"
          >
            <Tick02Icon
              height="15"
              width="15"
              className={`mt-1 shrink-0 ${isPro ? "text-accent" : "text-ink-faint"}`}
            />
            <PlanFeature feature={feature} />
          </div>
        ))}
    </div>
  );
}
