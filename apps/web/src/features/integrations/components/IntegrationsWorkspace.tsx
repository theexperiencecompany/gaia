"use client";

import { Kbd } from "@heroui/react";
import { ConnectIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import { ALL_CATEGORIES } from "@shared/integrations";
import { useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useHotkeys } from "react-hotkeys-hook";
import { create } from "zustand";
import { HeaderTitle } from "@/components/layout/headers/HeaderTitle";
import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { IntegrationSidebar } from "@/components/layout/sidebar/right-variants/IntegrationSidebar";
import { invalidateIntegrationCaches } from "@/features/integrations/api/queryKeys";
import {
  IntegrationsList,
  type IntegrationsView,
} from "@/features/integrations/components/IntegrationsList";
import { IntegrationsSearchInput } from "@/features/integrations/components/IntegrationsSearchInput";
import { CONNECT_LINK_ERROR_MESSAGES } from "@/features/integrations/constants/connect";
import { useCategoryParam } from "@/features/integrations/hooks/useCategoryParam";
import { useIntegrationDeepLink } from "@/features/integrations/hooks/useIntegrationDeepLink";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { usePendingDeepLink } from "@/features/integrations/hooks/usePendingDeepLink";
import { useSetHeader } from "@/hooks/layout/useHeader";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { toast } from "@/lib/toast";
import { useKeyConnectStore } from "@/stores/keyConnectStore";

interface IntegrationsSearchStore {
  query: string;
  setQuery: (q: string) => void;
}

// Local store shared solely between the mounted workspace header input and list
// so typing never calls `setHeader` or re-renders HeaderManager on every keystroke.
const useIntegrationsSearchStore = create<IntegrationsSearchStore>((set) => ({
  query: "",
  setQuery: (query) => set({ query }),
}));

function IntegrationsHeaderBar({
  view,
  inputRef,
  isMac,
  onEnterRef,
}: Readonly<{
  view: IntegrationsView;
  inputRef: React.RefObject<HTMLInputElement | null>;
  isMac: boolean;
  onEnterRef: React.RefObject<(() => void) | null>;
}>) {
  const query = useIntegrationsSearchStore((s) => s.query);
  const setQuery = useIntegrationsSearchStore((s) => s.setQuery);
  return (
    <div className="py-1 flex items-center justify-between w-full gap-4">
      <HeaderTitle
        icon={<ConnectIcon width={20} height={20} />}
        text={view === "mine" ? "Integrations" : "Marketplace"}
      />
      <IntegrationsSearchInput
        ref={inputRef}
        value={query}
        onChange={setQuery}
        onEnter={() => onEnterRef.current?.()}
        endContent={
          <div className="flex items-center gap-1.5">
            <Kbd>
              <Kbd.Abbr keyValue={isMac ? "command" : "ctrl"} />F
            </Kbd>
          </div>
        }
      />
    </div>
  );
}

interface IntegrationsWorkspaceProps {
  /** "mine" lists what the user has added; "marketplace" everything they could. */
  view: IntegrationsView;
}

/** The integrations page and the marketplace inside the app: one list, its search and its detail panel. */
export function IntegrationsWorkspace({
  view,
}: Readonly<IntegrationsWorkspaceProps>) {
  const queryClient = useQueryClient();
  const { isMac } = usePlatform();
  const setHeader = useSetHeader();

  // Refs
  const searchInputRef = useRef<HTMLInputElement>(null);

  // Integrations data and actions
  const {
    integrations,
    connectIntegration,
    connectAddableApp,
    disconnectIntegration,
    deleteCustomIntegration,
    publishIntegration,
    unpublishIntegration,
  } = useIntegrations();

  // The search resets when you leave; the category stays in the address.
  const searchQuery = useIntegrationsSearchStore((s) => s.query);
  const setSearchQuery = useIntegrationsSearchStore((s) => s.setQuery);
  const deferredSearchQuery = useDeferredValue(searchQuery);
  useEffect(() => {
    setSearchQuery("");
    return () => setSearchQuery("");
  }, [setSearchQuery]);
  const [selectedCategory, setSelectedCategory] = useCategoryParam();
  const clearFilters = useCallback(() => {
    setSearchQuery("");
    setSelectedCategory(ALL_CATEGORIES);
  }, [setSearchQuery, setSelectedCategory]);
  const firstIntegrationIdRef = useRef<string | null>(null);

  // Local state
  const [selectedIntegrationId, setSelectedIntegrationId] = useState<
    string | null
  >(null);
  const clearSelection = useCallback(() => setSelectedIntegrationId(null), []);

  const openKeyConnect = useKeyConnectStore((s) => s.open);

  // An app the user has not added is in no list of theirs, so the pressed row's own data opens it.
  const [pressedApp, setPressedApp] = useState<MyIntegrationItem | null>(null);
  const ownIntegration = useMemo(
    () => integrations.find((i) => i.id === selectedIntegrationId) ?? null,
    [integrations, selectedIntegrationId],
  );
  const isAdded = ownIntegration !== null;
  const selectedIntegration =
    ownIntegration ??
    (pressedApp?.id === selectedIntegrationId ? pressedApp : null);
  const openPressed = useCallback((integration: MyIntegrationItem) => {
    setPressedApp(integration);
    setSelectedIntegrationId(integration.id);
  }, []);

  // Stable handlers — clearing the selection unmounts the panel, which closes
  // the sidebar.
  const handleDisconnect = useCallback(
    async (id: string) => {
      await disconnectIntegration(id);
      setSelectedIntegrationId(null);
    },
    [disconnectIntegration],
  );
  const handleDelete = useCallback(
    async (id: string) => {
      await deleteCustomIntegration(id);
      setSelectedIntegrationId(null);
    },
    [deleteCustomIntegration],
  );
  const handlePublish = useCallback(
    (id: string) => publishIntegration(id),
    [publishIntegration],
  );
  const handleUnpublish = useCallback(
    (id: string) => unpublishIntegration(id),
    [unpublishIntegration],
  );

  const handleIntegrationClick = useCallback((integrationId: string) => {
    setSelectedIntegrationId(integrationId);
  }, []);

  const { markPending } = usePendingDeepLink(
    integrations,
    handleIntegrationClick,
  );
  // One from the marketplace that the user has not added is not theirs to remove.
  const isOwnCopy = ownIntegration?.source === "custom";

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
      invalidateIntegrationCaches(queryClient);
      // Open the sidebar for the freshly-connected integration; it settles when its tools land.
      markPending(integrationId);
    },
    onBearerRequired: (integrationId, name) => {
      const integration = integrations.find((i) => i.id === integrationId);
      if (!integration) {
        toast.error(
          `Couldn't open the connect form for ${name}. Refresh and try again.`,
        );
        return;
      }
      openKeyConnect(integration);
    },
    onFailed: (error) =>
      toast.error(`Connection failed: ${error || "Unknown error"}`),
    onOpen: (integrationId, { refresh }) => {
      if (refresh) {
        // Marketplace add / custom create — may not be in the cached list yet.
        markPending(integrationId);
        invalidateIntegrationCaches(queryClient);
      } else {
        handleIntegrationClick(integrationId);
      }
    },
    onConnectRequested: (integrationId, accountId) => {
      // A failed connect has already told the user why.
      connectIntegration(integrationId, { account_id: accountId }).catch(
        () => undefined,
      );
    },
    onConnectLinkFailed: (reason) => {
      const messages: Partial<Record<string, string>> =
        CONNECT_LINK_ERROR_MESSAGES;
      toast.error(
        messages[reason] ?? CONNECT_LINK_ERROR_MESSAGES.could_not_start,
      );
    },
  });

  // Handler for pressing Enter in search input (kept in ref so header never remounts on keystrokes)
  const enterHandlerRef = useRef<(() => void) | null>(null);
  useEffect(() => {
    enterHandlerRef.current = () => {
      if (firstIntegrationIdRef.current) {
        handleIntegrationClick(firstIntegrationIdRef.current);
      }
    };
  }, [handleIntegrationClick]);

  // Set header once per mount/view — typing updates the local search store directly.
  useEffect(() => {
    setHeader(
      <IntegrationsHeaderBar
        view={view}
        inputRef={searchInputRef}
        isMac={isMac}
        onEnterRef={enterHandlerRef}
      />,
    );
    return () => setHeader(null);
  }, [view, setHeader, isMac]);

  return (
    <div className="flex h-screen w-full flex-col">
      {selectedIntegration && (
        <RightSidebarPanel mode="sidebar" onClose={clearSelection}>
          <IntegrationSidebar
            integration={selectedIntegration}
            onConnect={
              isAdded
                ? connectIntegration
                : () => connectAddableApp(selectedIntegration)
            }
            onDisconnect={isAdded ? handleDisconnect : undefined}
            onDelete={isOwnCopy ? handleDelete : undefined}
            onPublish={isOwnCopy ? handlePublish : undefined}
            onUnpublish={isOwnCopy ? handleUnpublish : undefined}
            category={selectedIntegration.name}
          />
        </RightSidebarPanel>
      )}
      <div className="flex-1 overflow-y-auto pb-8">
        <div className="flex w-full justify-center px-5">
          <div className="w-full">
            <IntegrationsList
              view={view}
              onIntegrationClick={openPressed}
              searchQuery={deferredSearchQuery}
              selectedCategory={selectedCategory}
              setSelectedCategory={setSelectedCategory}
              clearFilters={clearFilters}
              firstIntegrationIdRef={firstIntegrationIdRef}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
