import type { MyIntegrationItem } from "@shared/api/generated";
import { getCategoryLabel, sortCategories } from "@shared/integrations";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { apiErrorMessage } from "@/lib/api/errorMessage";
import type { useAddableApps } from "../hooks/useAddableApps";
import { useIntegrations } from "../hooks/useIntegrations";
import { IntegrationSection } from "./IntegrationSection";

/** Rows a category shows before "Show all"; the server sends as many of the apps beyond the built-in ones. */
const ROWS_PER_CATEGORY = 6;

interface MarketplaceSectionsProps {
  addable: ReturnType<typeof useAddableApps>;
  builtInByCategory: Partial<Record<string, MyIntegrationItem[]>>;
  /** The built-in apps the search or the picked category leaves, best match first. */
  builtInListed: MyIntegrationItem[];
  isSearch: boolean;
  /** The picked category; null shows every category. */
  category: string | null;
  onCategoryChange: (category: string) => void;
  onConnect: (id: string) => void;
  onIntegrationClick?: (id: string) => void;
}

/** Every app there is, by category: the built-in ones first, then those the user adds by connecting them. */
export function MarketplaceSections({
  addable,
  builtInByCategory,
  builtInListed,
  isSearch,
  category,
  onCategoryChange,
  onConnect,
  onIntegrationClick,
}: Readonly<MarketplaceSectionsProps>) {
  const { connectAddableApp } = useIntegrations();
  const addableById = new Map(
    [
      ...addable.apps,
      ...addable.categories.flatMap((summary) => summary.first),
    ].map((app) => [app.id, app]),
  );

  const rows = {
    onConnect: (id: string) => {
      const app = addableById.get(id);
      // The connect's own toast reports a failure.
      if (app) connectAddableApp(app).catch(() => undefined);
      else onConnect(id);
    },
    onIntegrationClick,
    // An app has a detail panel once it is the user's.
    hasDetails: (id: string) => !addableById.has(id),
  };

  const loadError = addable.error && (
    <p className="mb-8 pl-4 text-sm text-ink-muted">
      {apiErrorMessage(addable.error) ??
        "Couldn't load every app. Try again in a moment."}
    </p>
  );

  if (isSearch || category !== null) {
    return (
      <>
        <IntegrationSection
          title={isSearch ? "Results" : getCategoryLabel(category ?? "")}
          integrations={[...builtInListed, ...addable.apps]}
          count={builtInListed.length + addable.total}
          footer={
            addable.hasNextPage && (
              <GaiaButton
                size="sm"
                variant="default-soft"
                isPending={addable.isFetchingNextPage}
                onPress={() => void addable.fetchNextPage()}
              >
                Show more ({addable.total - addable.apps.length} left)
              </GaiaButton>
            )
          }
          {...rows}
        />
        {loadError}
      </>
    );
  }

  const summaries = new Map(
    addable.categories.map((summary) => [summary.category as string, summary]),
  );
  const categories = sortCategories([
    ...new Set([...Object.keys(builtInByCategory), ...summaries.keys()]),
  ]);

  return (
    <>
      {loadError}
      {categories.map((key) => {
        const builtIn = builtInByCategory[key] ?? [];
        const summary = summaries.get(key);
        const count = builtIn.length + (summary?.total ?? 0);
        const shown = [...builtIn, ...(summary?.first ?? [])].slice(
          0,
          ROWS_PER_CATEGORY,
        );
        return (
          <IntegrationSection
            key={key}
            title={getCategoryLabel(key)}
            integrations={shown}
            count={count}
            footer={
              count > shown.length && (
                <GaiaButton
                  size="sm"
                  variant="default-soft"
                  onPress={() => onCategoryChange(key)}
                >
                  Show all {count}
                </GaiaButton>
              )
            }
            {...rows}
          />
        );
      })}
    </>
  );
}
