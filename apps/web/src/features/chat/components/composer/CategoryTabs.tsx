import { ScrollShadow } from "@heroui/react";
import { GridIcon } from "@icons";
import { getToolDisplayName } from "@shared/icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";

import { CategoryIntegrationStatus } from "./CategoryIntegrationStatus";

interface CategoryTabsProps {
  categories: string[];
  selectedCategory: string;
  categoryDisplayMap: Record<string, { displayName: string; iconUrl?: string }>;
  lockedCountByCategory: Record<string, number>;
  onCategoryChange: (category: string) => void;
}

/** The horizontal category tab row at the top of the slash command dropdown. */
export function CategoryTabs({
  categories,
  selectedCategory,
  categoryDisplayMap,
  lockedCountByCategory,
  onCategoryChange,
}: Readonly<CategoryTabsProps>) {
  return (
    <ScrollShadow orientation="horizontal" className="overflow-x-auto">
      <div className="flex min-w-max gap-1 px-2 py-2">
        {categories.map((category) => (
          <GaiaButton
            key={category}
            size="sm"
            variant={selectedCategory === category ? "default-soft" : "ghost"}
            tone={selectedCategory === category ? "strong" : "muted"}
            aria-pressed={selectedCategory === category}
            className="gap-1.5 font-medium"
            onPress={() => onCategoryChange(category)}
          >
            {category === "all" ? (
              <GridIcon size={16} strokeWidth={2} />
            ) : (
              <IntegrationIcon
                integrationId={category}
                iconUrl={categoryDisplayMap[category]?.iconUrl}
                size={16}
                showBackground
              />
            )}
            <span>
              {category === "all"
                ? "All"
                : (categoryDisplayMap[category]?.displayName ??
                  getToolDisplayName(category))}
            </span>
            <CategoryIntegrationStatus
              category={category}
              lockedCount={lockedCountByCategory[category] ?? 0}
            />
          </GaiaButton>
        ))}
      </div>
    </ScrollShadow>
  );
}
