import type { MyIntegrationItem } from "@shared/api/generated";
import { getCategoryLabel } from "@shared/integrations";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { apiErrorMessage } from "@/lib/api/errorMessage";
import type { useAddableApps } from "../hooks/useAddableApps";
import { useIntegrations } from "../hooks/useIntegrations";
import { categoryPanels } from "../lib/categoryPanels";
import { CategoryPanels } from "./CategoryPanels";
import { IntegrationRowAction, IntegrationSection } from "./IntegrationSection";

interface MarketplaceSectionsProps {
  addable: ReturnType<typeof useAddableApps>;
  builtInByCategory: Partial<Record<string, MyIntegrationItem[]>>;
  /** The built-in apps the search or the picked category leaves, best match first. */
  builtInListed: MyIntegrationItem[];
  /** What is typed in the search, trimmed. */
  search: string;
  /** The picked category; null shows every category. */
  category: string | null;
  onCategoryChange: (category: string) => void;
  onConnect: (id: string) => void;
  onIntegrationClick?: (integration: MyIntegrationItem) => void;
}

/** An app named what was typed comes before one that only reads like it, built in or not. */
function namedFirst(apps: MyIntegrationItem[], search: string) {
  const isNamed = ({ name }: MyIntegrationItem) =>
    name.toLowerCase().includes(search.toLowerCase());
  return [...apps.filter(isNamed), ...apps.filter((app) => !isNamed(app))];
}

/** Every app there is: a panel for each category, or one list for a search or a picked category. */
export function MarketplaceSections({
  addable,
  builtInByCategory,
  builtInListed,
  search,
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
  };

  const loadError = addable.error && (
    <p className="mb-8 pl-4 text-sm text-ink-muted">
      {apiErrorMessage(addable.error) ??
        "Couldn't load every app. Try again in a moment."}
    </p>
  );

  const isSearch = search !== "";
  if (isSearch || category !== null) {
    return (
      <>
        <IntegrationSection
          title={isSearch ? "Results" : getCategoryLabel(category ?? "")}
          integrations={namedFirst([...builtInListed, ...addable.apps], search)}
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

  const builtIn = Object.values(builtInByCategory).flatMap(
    (apps) => apps ?? [],
  );
  const totals = new Map(
    Object.entries(builtInByCategory).map(([key, apps]) => [
      key,
      apps?.length ?? 0,
    ]),
  );
  for (const { category: key, total } of addable.categories)
    totals.set(key, (totals.get(key) ?? 0) + total);

  return (
    <>
      {loadError}
      <CategoryPanels
        panels={categoryPanels(
          [...builtIn, ...addable.categories.flatMap(({ first }) => first)],
          totals,
        )}
        onShowAll={onCategoryChange}
        onOpen={onIntegrationClick && ((app) => () => onIntegrationClick(app))}
        actionOf={(app) => (
          <IntegrationRowAction integration={app} onConnect={rows.onConnect} />
        )}
      />
    </>
  );
}
