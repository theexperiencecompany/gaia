import { GaiaButton } from "@/components/shared/GaiaButton";
import { apiErrorMessage } from "@/lib/api/errorMessage";
import type { useComposioApps } from "../hooks/useComposioApps";
import { useIntegrations } from "../hooks/useIntegrations";
import { IntegrationSection } from "./IntegrationSection";

interface MoreAppsSectionProps {
  composio: ReturnType<typeof useComposioApps>;
}

/** Composio's apps the user can add: connecting one adds it to their account. */
export function MoreAppsSection({ composio }: Readonly<MoreAppsSectionProps>) {
  const { connectComposioApp } = useIntegrations();
  const { apps, total, error } = composio;

  const handleConnect = (id: string) => {
    const app = apps.find((item) => item.id === id);
    // The connect's own toast reports a failure.
    if (app) connectComposioApp(app).catch(() => undefined);
  };

  if (error) {
    return (
      <p className="mb-8 pl-4 text-sm text-ink-muted">
        {apiErrorMessage(error) ??
          "Couldn't load more apps. Try again in a moment."}
      </p>
    );
  }

  return (
    <IntegrationSection
      title="More apps"
      integrations={apps}
      count={total}
      onConnect={handleConnect}
      footer={
        composio.hasNextPage && (
          <GaiaButton
            size="sm"
            variant="default-soft"
            isPending={composio.isFetchingNextPage}
            onPress={() => void composio.fetchNextPage()}
          >
            Show more ({total - apps.length} left)
          </GaiaButton>
        )
      }
    />
  );
}
