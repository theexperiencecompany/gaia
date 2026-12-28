import type { MyIntegrationItem } from "@shared/api/generated";
import Link from "next/link";
import type { ReactNode } from "react";
import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type {
  CategoryPanel,
  PanelApp,
} from "@/features/integrations/lib/categoryPanels";
import { IntegrationIcon } from "./IntegrationIcon";
import { PublisherName } from "./PublisherName";

type ListedApp = PanelApp &
  Pick<MyIntegrationItem, "name" | "description" | "iconUrl" | "creator">;

interface CategoryPanelsProps<App extends ListedApp> {
  readonly panels: readonly CategoryPanel<App>[];
  readonly onShowAll: (category: string) => void;
  /** The page an app's row leads to. */
  readonly hrefOf?: (app: App) => string;
  /** What pressing an app's row does; undefined leaves the row unpressable. */
  readonly onOpen?: (app: App) => (() => void) | undefined;
  /** Sits at the end of an app's row. */
  readonly actionOf?: (app: App) => ReactNode;
}

const ROW_CLASS =
  "flex min-w-0 flex-1 items-center gap-4 py-3.5 text-left outline-none";

function AppRow<App extends ListedApp>({
  app,
  href,
  onOpen,
  action,
}: Readonly<{
  app: App;
  href?: string;
  onOpen?: () => void;
  action?: ReactNode;
}>) {
  const body = (
    <>
      {/* The tile is the logo's edge, so a white logo draws none of its own. */}
      <span className="flex size-11 shrink-0 items-center justify-center rounded-app-icon bg-card [--image-edge:transparent]">
        <IntegrationIcon
          integrationId={app.id}
          iconUrl={app.iconUrl}
          category={app.category}
          size={26}
        />
      </span>
      <span className="min-w-0">
        <span className="flex min-w-0 items-baseline gap-2">
          <span className="truncate font-medium text-ink-strong">
            {app.name}
          </span>
          <PublisherName creator={app.creator} />
        </span>
        <span className="line-clamp-1 text-sm text-ink-muted">
          {app.description}
        </span>
      </span>
    </>
  );
  let row = <div className={ROW_CLASS}>{body}</div>;
  if (href)
    row = (
      <Link href={href} className={ROW_CLASS}>
        {body}
      </Link>
    );
  else if (onOpen)
    row = (
      <Press className={`${ROW_CLASS} cursor-pointer`} onPress={onOpen}>
        {body}
      </Press>
    );

  return (
    <li className="-mx-3 flex items-center gap-3 rounded-2xl px-3 transition-colors hover:bg-card-hover">
      {row}
      {action && <div className="shrink-0">{action}</div>}
    </li>
  );
}

/** Each kind of work and its apps, one panel to a category. */
export function CategoryPanels<App extends ListedApp>({
  panels,
  onShowAll,
  hrefOf,
  onOpen,
  actionOf,
}: CategoryPanelsProps<App>) {
  return (
    <div className="@container">
      <ul className="grid grid-cols-1 gap-4 @3xl:grid-cols-2">
        {panels.map(({ category, title, text, apps, total }) => (
          <li
            key={category}
            className="flex flex-col rounded-5xl bg-panel p-6 sm:p-9"
          >
            <h2 className="text-pretty text-xl leading-snug font-semibold tracking-tight text-ink-faint">
              <span className="text-ink-strong">{title}</span> {text}
            </h2>
            <ul className="mt-5 mb-4 flex flex-col gap-1">
              {apps.map((app) => (
                <AppRow
                  key={app.id}
                  app={app}
                  href={hrefOf?.(app)}
                  onOpen={onOpen?.(app)}
                  action={actionOf?.(app)}
                />
              ))}
            </ul>
            {total > apps.length && (
              <GaiaButton
                size="sm"
                variant="default-soft"
                className="mt-auto self-start"
                onPress={() => onShowAll(category)}
              >
                Show all {total}
              </GaiaButton>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
