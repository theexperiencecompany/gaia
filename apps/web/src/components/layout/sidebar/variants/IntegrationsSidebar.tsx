"use client";

import { Kbd, ScrollShadow, Tooltip } from "@heroui/react";
import { ConnectIcon, InternetIcon, PuzzleIcon, Search01Icon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import {
  ALL_CATEGORIES,
  getCategoryLabel,
  isInUse,
} from "@shared/integrations";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import {
  APP_MARKETPLACE_PATH,
  integrationPagePath,
  MY_INTEGRATIONS_PATH,
} from "@/features/integrations/constants/connect";
import { useCategoryParam } from "@/features/integrations/hooks/useCategoryParam";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useMarketplaceCategories } from "@/features/integrations/hooks/useMarketplaceCategories";
import { usePathname } from "@/i18n/navigation";
import { useIntegrationModalActions } from "@/stores/uiStore";

function renderIntegrationItem(integration: MyIntegrationItem) {
  const isConnected = integration.status === "connected";
  const isPending = integration.connectionState === "pending";
  const isPublic = integration.isPublic === true;

  return (
    <LinkButton
      key={integration.id}
      href={integrationPagePath(integration.id)}
      scroll={false}
      fullWidth
      className="justify-start text-start text-sm"
      variant="nav"
      tone="faint"
      hoverTone="body"
      inset="tight"
      size="sm"
    >
      <div className="relative">
        <IntegrationIcon
          integrationId={integration.id}
          iconUrl={integration.iconUrl}
          size={18}
        />
      </div>
      <div className="flex items-center justify-between w-full">
        <TruncatedText>{integration.name}</TruncatedText>

        <div className="flex items-center gap-2">
          {isPublic && (
            <InternetIcon width={14} height={14} className="text-accent" />
          )}
          {isConnected && (
            <span className="h-1.5 w-1.5 rounded-full bg-success" />
          )}
          {isPending && (
            <span className="h-1.5 w-1.5 rounded-full bg-warning" />
          )}
        </div>
      </div>
    </LinkButton>
  );
}

/** The marketplace's categories, in the place the user's integrations have on their own page. */
function MarketplaceCategories() {
  const categories = useMarketplaceCategories({ enabled: true });
  const [selected, pick] = useCategoryParam();
  return [ALL_CATEGORIES, ...categories].map((category) => (
    <GaiaButton
      key={category}
      variant={category === selected ? "nav-active" : "nav"}
      size="sm"
      fullWidth
      className="justify-start text-sm"
      aria-current={category === selected ? "true" : undefined}
      onPress={() => pick(category)}
    >
      {category === ALL_CATEGORIES ? "All apps" : getCategoryLabel(category)}
    </GaiaButton>
  ));
}

/**
 * The left nav of the integrations page: the user's own integrations, each opening the page's
 * sidebar through its link, so the page owns the one panel. In the marketplace they fold into one
 * row, and the categories take their place.
 */
export default function IntegrationsSidebar() {
  const { openIntegrationModal } = useIntegrationModalActions();
  const { integrations } = useIntegrations();
  const isMarketplace = usePathname().startsWith(APP_MARKETPLACE_PATH);
  const mine = integrations.filter(isInUse);

  return (
    <div className="flex flex-col space-y-3">
      <Tooltip>
        <GaiaButton
          variant="nav-accent"
          className="w-full justify-start text-sm"
          size="sm"
          onPress={openIntegrationModal}
          data-keyboard-shortcut="create-integration"
        >
          <PuzzleIcon className="h-4 w-4 outline-0" />
          Add MCP server
        </GaiaButton>
        <Tooltip.Content placement="right">
          <span className="flex items-center gap-2">
            Add MCP server
            <Kbd className="text-3xs">C</Kbd>
          </span>
        </Tooltip.Content>
      </Tooltip>

      <LinkButton
        href={isMarketplace ? MY_INTEGRATIONS_PATH : APP_MARKETPLACE_PATH}
        fullWidth
        className="justify-start text-sm"
        variant="nav"
        size="sm"
      >
        {isMarketplace ? (
          <>
            <ConnectIcon className="h-4 w-4" />
            My integrations
            {mine.length > 0 && (
              <span className="ml-auto text-xs text-ink-faint tabular-nums">
                {mine.length}
              </span>
            )}
          </>
        ) : (
          <>
            <Search01Icon className="h-4 w-4" />
            Browse marketplace
          </>
        )}
      </LinkButton>

      {(isMarketplace || mine.length > 0) && (
        <div className="space-y-1">
          {isMarketplace && (
            <p className="px-3 text-xs text-ink-faint">Marketplace</p>
          )}
          <ScrollShadow className="max-h-[calc(100vh-27rem)]" hideScrollBar>
            <div className="space-y-0.5">
              {isMarketplace ? (
                <MarketplaceCategories />
              ) : (
                mine.map((integration) => renderIntegrationItem(integration))
              )}
            </div>
          </ScrollShadow>
        </div>
      )}
    </div>
  );
}
