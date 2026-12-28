import { ALL_CATEGORIES, getCategoryLabel } from "@shared/integrations";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import { MY_INTEGRATIONS_PATH } from "../constants/connect";

interface MarketplaceTrailProps {
  category: string;
  onCategoryChange: (category: string) => void;
}

const CURRENT_CLASS = "px-2 text-sm text-ink-body";

function Separator() {
  return (
    <span aria-hidden className="text-sm text-ink-ghost">
      /
    </span>
  );
}

/** The way back from the marketplace: to the user's own integrations, or from a category to every app. */
export function MarketplaceTrail({
  category,
  onCategoryChange,
}: Readonly<MarketplaceTrailProps>) {
  const isAll = category === ALL_CATEGORIES;
  return (
    <nav aria-label="Breadcrumb" className="flex items-center">
      <LinkButton
        href={MY_INTEGRATIONS_PATH}
        size="sm"
        variant="ghost"
        tone="muted"
        inset="tight"
        className="text-sm"
      >
        <ChevronLeft className="size-4" />
        My integrations
      </LinkButton>
      <Separator />
      {isAll ? (
        <span aria-current="page" className={CURRENT_CLASS}>
          Marketplace
        </span>
      ) : (
        <>
          <GaiaButton
            size="sm"
            variant="ghost"
            tone="muted"
            inset="tight"
            className="text-sm"
            onPress={() => onCategoryChange(ALL_CATEGORIES)}
          >
            Marketplace
          </GaiaButton>
          <Separator />
          <span aria-current="page" className={CURRENT_CLASS}>
            {getCategoryLabel(category)}
          </span>
        </>
      )}
    </nav>
  );
}
