"use client";

import { Button } from "@heroui/button";
import { Kbd } from "@heroui/kbd";
import {
  INTEGRATIONS_CLEAR_SEARCH_EVENT,
  INTEGRATIONS_OPEN_EVENT,
  INTEGRATIONS_REACT_REFRESH_EVENT,
  INTEGRATIONS_REFRESH_EVENT,
  INTEGRATIONS_SEARCH_EVENT,
} from "@heygaia/effect-ui/pages/integrations/events";
import { ConnectIcon, MessageFavourite02Icon } from "@icons";
import { useQueryClient } from "@tanstack/react-query";
import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useHotkeys } from "react-hotkeys-hook";
import { EffectIntegrationsBranch } from "@/components/effect/EffectIntegrationsBranch";
import { HeaderTitle } from "@/components/layout/headers/HeaderTitle";
import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { IntegrationSidebar } from "@/components/layout/sidebar/right-variants/IntegrationSidebar";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { integrationsApi } from "@/features/integrations/api/integrationsApi";
import {
  integrationKeys,
  toolKeys,
} from "@/features/integrations/api/queryKeys";
import { BearerTokenModal } from "@/features/integrations/components/BearerTokenModal";
import { IntegrationsBanner } from "@/features/integrations/components/IntegrationsBanner";
import { IntegrationsList } from "@/features/integrations/components/IntegrationsList";
import { IntegrationsSearchInput } from "@/features/integrations/components/IntegrationsSearchInput";
import { ALL_CATEGORIES } from "@/features/integrations/constants/categories";
import { CONNECT_LINK_ERROR_MESSAGES } from "@/features/integrations/constants/connect";
import { useBearerTokenModal } from "@/features/integrations/hooks/useBearerTokenModal";
import { useIntegrationDeepLink } from "@/features/integrations/hooks/useIntegrationDeepLink";
import { useIntegrationSearch } from "@/features/integrations/hooks/useIntegrationSearch";
import { useIntegrationStatusWebSocket } from "@/features/integrations/hooks/useIntegrationStatusWebSocket";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { usePendingDeepLink } from "@/features/integrations/hooks/usePendingDeepLink";
import { usePostConnectSettlePolling } from "@/features/integrations/hooks/usePostConnectSettlePolling";
import ContactSupportModal from "@/features/support/components/ContactSupportModal";
import { useHeader } from "@/hooks/layout/useHeader";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { toast } from "@/lib/toast";
import { useIntegrationModalActions } from "@/stores/uiStore";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface IntegrationsPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default function IntegrationsPage({
  searchParams,
}: IntegrationsPageProps) {
  const { effect } = use(searchParams);

  return <IntegrationsView effect={effect === "1" && EFFECT_UI_ENABLED} />;
}

/**
 * The route shell stays React while the list is ported: the header and its
 * search field, the banner, the right sidebar, and the request modal. With
 * `?effect=1` the category filter and the catalog render in one Effect UI
 * root; the two trees share the search query and the sidebar through the
 * document events in `@heygaia/effect-ui/pages/integrations/events`.
 */
function IntegrationsView({ effect }: { effect: boolean }) {
  const queryClient = useQueryClient();
  const { isMac } = usePlatform();
  const { setHeader } = useHeader();
  const { openIntegrationModal } = useIntegrationModalActions();

  // Refs
  const searchInputRef = useRef<HTMLInputElement>(null);

  // Integrations data and actions
  const {
    integrations,
    connectIntegration,
    disconnectIntegration,
    deleteCustomIntegration,
    publishIntegration,
    unpublishIntegration,
    refetch,
  } = useIntegrations();

  // An integration can die while this page is open (Composio revokes the grant,
  // or a tool call hits a dead account) — flip it to Reconnect without a refresh.
  useIntegrationStatusWebSocket();

  // Search + category filter — page-owned, so they reset when you leave.
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedCategory, setSelectedCategory] = useState(ALL_CATEGORIES);

  // In the Effect UI branch the search input is still this one, so every
  // change has to reach the Effect root.
  const publishSearch = useCallback(
    (value: string) => {
      if (!effect) return;
      document.dispatchEvent(
        new CustomEvent(INTEGRATIONS_SEARCH_EVENT, { detail: value }),
      );
    },
    [effect],
  );

  const clearSearch = useCallback(() => {
    setSearchQuery("");
    publishSearch("");
  }, [publishSearch]);

  const handleSearchChange = useCallback(
    (value: string) => {
      setSearchQuery(value);
      publishSearch(value);
    },
    [publishSearch],
  );

  const clearFilters = useCallback(() => {
    setSearchQuery("");
    setSelectedCategory(ALL_CATEGORIES);
    publishSearch("");
  }, [publishSearch]);

  const { filteredIntegrations } = useIntegrationSearch(
    integrations,
    searchQuery,
    selectedCategory,
  );

  // Local state
  const [selectedIntegrationId, setSelectedIntegrationId] = useState<
    string | null
  >(null);
  const clearSelection = useCallback(() => setSelectedIntegrationId(null), []);
  const [isSupportModalOpen, setIsSupportModalOpen] = useState(false);

  // The Effect root owns its own query cache; tell it when the React side
  // changed a connection so the list does not show a stale chip.
  const notifyEffectRefresh = useCallback(() => {
    if (!effect) return;
    document.dispatchEvent(new Event(INTEGRATIONS_REFRESH_EVENT));
  }, [effect]);

  // Bearer-token connect modal (MCP `status=bearer_required` flow).
  const bearer = useBearerTokenModal({
    connect: (id, token) => integrationsApi.addIntegration(id, token),
    onConnected: (_id, result) => {
      toast.success(`Connected to ${result.name}`);
      refetch();
      queryClient.invalidateQueries({ queryKey: toolKeys.all });
      notifyEffectRefresh();
    },
  });

  const selectedIntegration = useMemo(
    () => integrations.find((i) => i.id === selectedIntegrationId) ?? null,
    [integrations, selectedIntegrationId],
  );

  // Stable handlers — clearing the selection unmounts the panel, which closes
  // the sidebar.
  const handleDisconnect = useCallback(
    async (id: string) => {
      await disconnectIntegration(id);
      setSelectedIntegrationId(null);
      notifyEffectRefresh();
    },
    [disconnectIntegration, notifyEffectRefresh],
  );
  const handleDelete = useCallback(
    async (id: string) => {
      await deleteCustomIntegration(id);
      setSelectedIntegrationId(null);
      notifyEffectRefresh();
    },
    [deleteCustomIntegration, notifyEffectRefresh],
  );
  const handlePublish = useCallback(
    (id: string) => publishIntegration(id),
    [publishIntegration],
  );
  const handleUnpublish = useCallback(
    async (id: string) => {
      await unpublishIntegration(id);
      notifyEffectRefresh();
    },
    [unpublishIntegration, notifyEffectRefresh],
  );

  const handleIntegrationClick = useCallback((integrationId: string) => {
    setSelectedIntegrationId(integrationId);
  }, []);

  const { markPending } = usePendingDeepLink(
    integrations,
    handleIntegrationClick,
  );
  // Poll until a freshly-connected integration's tools finish discovering.
  const { beginSettling, settlingIntegrationId } =
    usePostConnectSettlePolling(integrations);

  const isSelectedSettling = selectedIntegration
    ? settlingIntegrationId === selectedIntegration.id
    : false;

  const isCustomIntegration = selectedIntegration?.source === "custom";

  // Keyboard shortcut to focus search input
  useHotkeys(
    "mod+f",
    (e) => {
      e.preventDefault();
      searchInputRef.current?.focus();
    },
    {
      enableOnFormTags: true,
    },
  );

  // All backend connect-callback query params flow through one reactive hook.
  useIntegrationDeepLink({
    onConnected: (integrationId, name) => {
      if (name) toast.success(`Connected to ${name}`);
      refetch();
      queryClient.invalidateQueries({ queryKey: toolKeys.all });
      // Open the sidebar for the freshly-connected integration and poll until
      // its tools finish discovering in the background (see the poller below).
      markPending(integrationId);
      beginSettling(integrationId);
      notifyEffectRefresh();
    },
    onBearerRequired: (integrationId, name) => bearer.open(integrationId, name),
    onFailed: (error) =>
      toast.error(`Connection failed: ${error || "Unknown error"}`),
    onOpen: (integrationId, { refresh }) => {
      if (refresh) {
        // Marketplace add / custom create — may not be in the cached list yet.
        markPending(integrationId);
        queryClient.invalidateQueries({ queryKey: integrationKeys.all });
        queryClient.invalidateQueries({ queryKey: toolKeys.all });
        notifyEffectRefresh();
      } else {
        handleIntegrationClick(integrationId);
      }
    },
    onConnectRequested: (integrationId, accountId) => {
      void connectIntegration(integrationId, {
        accountId: accountId ?? undefined,
      });
    },
    onConnectLinkFailed: (reason) => {
      const messages: Partial<Record<string, string>> =
        CONNECT_LINK_ERROR_MESSAGES;
      toast.error(
        messages[reason] ?? CONNECT_LINK_ERROR_MESSAGES.could_not_start,
      );
    },
  });

  // The Effect root's row click and Clear filters, arriving from its tree.
  useEffect(() => {
    if (!effect) return;

    const onClearSearch = () => setSearchQuery("");
    const onOpen = (event: Event) => {
      const id = (event as CustomEvent<unknown>).detail;
      if (typeof id === "string") setSelectedIntegrationId(id);
    };
    const onReactRefresh = () => {
      queryClient.invalidateQueries({ queryKey: integrationKeys.all });
      queryClient.invalidateQueries({ queryKey: toolKeys.all });
    };

    document.addEventListener(INTEGRATIONS_CLEAR_SEARCH_EVENT, onClearSearch);
    document.addEventListener(INTEGRATIONS_OPEN_EVENT, onOpen);
    document.addEventListener(INTEGRATIONS_REACT_REFRESH_EVENT, onReactRefresh);

    return () => {
      document.removeEventListener(
        INTEGRATIONS_CLEAR_SEARCH_EVENT,
        onClearSearch,
      );
      document.removeEventListener(INTEGRATIONS_OPEN_EVENT, onOpen);
      document.removeEventListener(
        INTEGRATIONS_REACT_REFRESH_EVENT,
        onReactRefresh,
      );
    };
  }, [effect, queryClient]);

  // Handler for pressing Enter in search input
  const handleEnterSearch = useCallback(() => {
    if (filteredIntegrations.length > 0) {
      handleIntegrationClick(filteredIntegrations[0].id);
    }
  }, [filteredIntegrations, handleIntegrationClick]);

  // Set header with search input
  useEffect(() => {
    setHeader(
      <div className="py-1 flex items-center justify-between w-full gap-4">
        <HeaderTitle
          icon={<ConnectIcon width={20} height={20} />}
          text="Integrations"
        />
        <IntegrationsSearchInput
          ref={searchInputRef}
          value={searchQuery}
          onChange={handleSearchChange}
          onClear={clearSearch}
          onEnter={handleEnterSearch}
          endContent={
            <div className="flex items-center gap-1.5">
              <Kbd keys={[isMac ? "command" : "ctrl"]}>F</Kbd>
            </div>
          }
        />
      </div>,
    );
    return () => setHeader(null);
  }, [
    searchQuery,
    handleSearchChange,
    clearSearch,
    setHeader,
    isMac,
    handleEnterSearch,
  ]);

  const handleRequestIntegration = () => {
    setIsSupportModalOpen(true);
  };

  return (
    <div className="flex h-screen w-full flex-col">
      {selectedIntegration && (
        <RightSidebarPanel mode="sidebar" onClose={clearSelection}>
          <IntegrationSidebar
            integration={selectedIntegration}
            onConnect={connectIntegration}
            onDisconnect={handleDisconnect}
            onDelete={isCustomIntegration ? handleDelete : undefined}
            onPublish={isCustomIntegration ? handlePublish : undefined}
            onUnpublish={isCustomIntegration ? handleUnpublish : undefined}
            category={selectedIntegration.name}
            isSettling={isSelectedSettling}
          />
        </RightSidebarPanel>
      )}
      <div className="absolute right-4 bottom-4 z-1">
        <Button
          color="primary"
          endContent={<MessageFavourite02Icon width={17} height={17} />}
          onPress={handleRequestIntegration}
        >
          Request an Integration
        </Button>
      </div>

      <div className="flex-1 overflow-y-auto pb-20">
        <div className="flex w-full justify-center px-5">
          <div className="w-full">
            {effect ? (
              <>
                <div className="my-8">
                  <IntegrationsBanner onAddMcpServer={openIntegrationModal} />
                </div>
                <EffectIntegrationsBranch apiBaseUrl={API_BASE_URL} />
              </>
            ) : (
              <IntegrationsList
                onIntegrationClick={handleIntegrationClick}
                searchQuery={searchQuery}
                selectedCategory={selectedCategory}
                setSelectedCategory={setSelectedCategory}
                clearFilters={clearFilters}
              />
            )}
          </div>
        </div>
      </div>

      <ContactSupportModal
        isOpen={isSupportModalOpen}
        onOpenChange={() => setIsSupportModalOpen((prev) => !prev)}
        initialValues={{
          type: "feature",
          title: "Integration Request",
          description:
            "I would like to request a new integration for:\n\n[Please describe the integration you need and how you plan to use it]",
        }}
      />

      <BearerTokenModal
        isOpen={bearer.isOpen}
        onClose={bearer.close}
        integrationId={bearer.integrationId}
        integrationName={bearer.integrationName}
        onSubmit={bearer.submit}
      />
    </div>
  );
}
