"use client";

import { usePathname } from "next/navigation";
import {
  type ReactNode,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { create } from "zustand";
import HeaderManager from "@/components/layout/headers/HeaderManager";
import StatusBanner from "@/components/layout/StatusBanner";
import Sidebar from "@/components/layout/sidebar/MainSidebar";
import RightSidebarSlot, {
  RightSidebarSlotProvider,
} from "@/components/layout/sidebar/RightSidebarSlot";
import { PaidShellOverlays } from "@/components/layouts/PaidShellOverlays";
import {
  MAIN_CONTENT_ID,
  SkipToContentLink,
} from "@/components/navigation/SkipToContentLink";
import SuspenseLoader from "@/components/shared/SuspenseLoader";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { ImpersonationBanner } from "@/features/auth/components/ImpersonationBanner";
import { UNPAID_APP_ROUTES } from "@/features/auth/constants";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import useFetchUser from "@/features/auth/hooks/useFetchUser";
import { useOnboardingGuard } from "@/features/auth/hooks/useOnboardingGuard";
import { FirstStepsMenu } from "@/features/first-steps";
import { useClearPaywallWhenPaid } from "@/features/pricing/hooks/useClearPaywallWhenPaid";
import { usePlanAllowsAppSession } from "@/features/pricing/hooks/useEntitlement";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { useIsMobile } from "@/hooks/ui/useMobile";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { useBackgroundSync } from "@/hooks/useBackgroundSync";
import { useElectron } from "@/hooks/useElectron";
import { useOwnDeviceChats } from "@/hooks/useOwnDeviceChats";
import { stripLocalePrefix } from "@/i18n/config";
import ProvidersLayout from "@/layouts/ProvidersLayout";
import SidebarLayout, { CustomSidebarTrigger } from "@/layouts/SidebarLayout";
import { SidebarSkeleton } from "@/layouts/SidebarSkeleton";
import { apiOrigin } from "@/lib/api/client";
import { clientLazy } from "@/lib/clientLazy";
import { cn } from "@/lib/utils";
import { useChatStoreSync } from "@/stores/chatStore";
import { useKeyConnectStore } from "@/stores/keyConnectStore";
import { useLayoutSidebar } from "@/stores/layoutStore";
import { useMaintenanceStore } from "@/stores/maintenanceStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

const Toaster = clientLazy(() =>
  import("@/components/ui/Toaster").then((m) => ({ default: m.Toaster })),
);

const AccountLockedScreen = clientLazy(() =>
  import("@/features/auth/components/AccountLockedScreen").then((m) => ({
    default: m.AccountLockedScreen,
  })),
);
const MaintenanceScreen = clientLazy(() =>
  import("@/features/maintenance/components/MaintenanceScreen").then((m) => ({
    default: m.MaintenanceScreen,
  })),
);
const MobileSidebarSwipe = clientLazy(() =>
  import("@/components/layouts/MobileSidebarSwipe").then((m) => ({
    default: m.MobileSidebarSwipe,
  })),
);
const UpgradeModal = clientLazy(() =>
  import("@/features/pricing/components/UpgradeModal").then((m) => ({
    default: m.UpgradeModal,
  })),
);
const KeyConnectModal = clientLazy(() =>
  import("@/features/integrations/components/KeyConnectModal").then((m) => ({
    default: m.KeyConnectModal,
  })),
);

interface HeaderSidebarTriggerProps {
  className?: string;
}

const HeaderSidebarTrigger = ({ className }: HeaderSidebarTriggerProps) => {
  return (
    <div className={className}>
      {/* No hover background: the trigger sits in the native title bar next
          to the traffic lights, so a hover box makes it read heavier and
          slightly off-centre. The tooltip remains as the affordance. */}
      <CustomSidebarTrigger className="hover:bg-transparent" />
    </div>
  );
};

interface ShellTitleBarProps {
  collapsed: boolean;
  /** The sidebar trigger and route header, mounted only with the paid session. */
  showControls: boolean;
}

const ShellTitleBar = ({ collapsed, showControls }: ShellTitleBarProps) => {
  const { isElectron } = useElectron();
  const { isMac } = usePlatform();

  // On macOS desktop, the top-left corner belongs to the hiddenInset window
  // controls once the sidebar collapses (offcanvas), so the re-open trigger
  // must clear them horizontally.
  const clearTrafficLights = isElectron && isMac && collapsed;

  return (
    <header
      className={cn(
        // Desktop only: the 44px band centres the 36px controls at y=22,
        // the macOS hiddenInset traffic-light centre (y=16, 12px tall).
        isElectron
          ? "flex h-11 shrink-0 items-center justify-between px-2"
          : "flex shrink-0 items-center justify-between p-2",
        clearTrafficLights && "pl-20",
        // Collapsed sidebar no longer supplies the visual separation,
        // so the top bar takes the border itself.
        isElectron && collapsed && "border-b border-line",
        // Makes the top bar the macOS hiddenInset drag region; buttons
        // opt back out via the .electron-drag descendant rule in globals.css.
        isElectron && isMac && "electron-drag",
      )}
    >
      {showControls && (
        <>
          <HeaderSidebarTrigger
            // The collapsed border eats 1px of the header's content box,
            // which centres the 36px trigger 0.5px high (21.5 vs the
            // lights' 22). Nudge it back down so it sits pixel-perfect.
            className={
              isElectron && collapsed ? "translate-y-[0.5px]" : undefined
            }
          />
          <HeaderManager />
          <FirstStepsMenu />
        </>
      )}
    </header>
  );
};

export function MainLayoutShell({
  children,
}: Readonly<{ children: ReactNode }>) {
  const deletion = useCurrentUser()?.deletion;
  // Nothing of the app mounts behind it: every request but restore would be refused.
  if (deletion) return <LockedShell eraseAfter={deletion.erase_after} />;
  return (
    <ProvidersLayout>
      <AppShell>{children}</AppShell>
    </ProvidersLayout>
  );
}

/** Asks /me again: the account may have been restored on another device. */
function RecheckUser() {
  useFetchUser();
  return null;
}

function LockedShell({ eraseAfter }: Readonly<{ eraseAfter: string }>) {
  return (
    <>
      <Toaster position="top-right" />
      <Suspense fallback={null}>
        <RecheckUser />
      </Suspense>
      <AccountLockedScreen eraseAfter={eraseAfter} />
    </>
  );
}

/** Isolates shell-wide effects so their pathname/store reads never re-render AppShell. */
function AppShellEffects({
  appSessionEnabled,
  billingEnabled,
}: Readonly<{ appSessionEnabled: boolean; billingEnabled: boolean }>) {
  useOnboardingGuard();
  useOwnDeviceChats();
  useBackgroundSync(appSessionEnabled);
  useChatStoreSync();
  return billingEnabled ? <PaywallClearEffect /> : null;
}

function PaywallClearEffect() {
  useClearPaywallWhenPaid();
  return null;
}

function LazyUpgradeModal() {
  const open = useUpgradeModalStore((s) => s.open);
  const [hasOpened, setHasOpened] = useState(false);
  if (open && !hasOpened) setHasOpened(true);
  return hasOpened ? <UpgradeModal /> : null;
}

function LazyKeyConnectModal() {
  const active = useKeyConnectStore((s) => s.isOpen || s.integration !== null);
  const [hasOpened, setHasOpened] = useState(false);
  if (active && !hasOpened) setHasOpened(true);
  return hasOpened ? <KeyConnectModal /> : null;
}

function LazyMaintenanceScreen() {
  const active = useMaintenanceStore((s) => s.active);
  return active ? <MaintenanceScreen /> : null;
}

/** Only subscribes to usePathname while the session is not yet enabled (unpaid/boot). */
function UnpaidSidebarGate() {
  const pathname = usePathname();
  return UNPAID_APP_ROUTES.includes(pathname) ? null : <SidebarSkeleton />;
}

/** Only subscribes to usePathname while the session is not yet enabled (unpaid/boot). */
function UnpaidPageGate({ children }: Readonly<{ children: ReactNode }>) {
  const pathname = usePathname();
  return UNPAID_APP_ROUTES.includes(pathname) ? (
    children
  ) : (
    <SuspenseLoader fullHeight />
  );
}

/** Auto-closes the mobile drawer when the route changes (only mounted while mobile drawer is open). */
function MobileSidebarRouteCloser({
  onClose,
}: Readonly<{ onClose: () => void }>) {
  const pathname = usePathname();
  const initialPathnameRef = useRef(pathname);
  useEffect(() => {
    if (pathname !== initialPathnameRef.current) {
      onClose();
    }
  }, [pathname, onClose]);
  return null;
}

function readInitialIsUnpaidRoute(): boolean {
  if (typeof window === "undefined") return false;
  return UNPAID_APP_ROUTES.includes(
    stripLocalePrefix(window.location.pathname),
  );
}

const useUnpaidRouteStore = create<{
  isUnpaidRoute: boolean;
  setIsUnpaidRoute: (value: boolean) => void;
}>((set) => ({
  isUnpaidRoute: readInitialIsUnpaidRoute(),
  setIsUnpaidRoute: (isUnpaidRoute) => set({ isUnpaidRoute }),
}));

/**
 * Only mounted during the brief window where a signed-in user's plan is not yet
 * settled (`!planAllows && !!userId`). Keeps `AppShellFrame` permanently mounted
 * so flipping `planAllows` from false → true never remounts the shell, while
 * unmounting the `usePathname()` subscriber as soon as the plan settles.
 */
function UnpaidRouteWatcher() {
  const pathname = usePathname();
  const isUnpaidRoute = UNPAID_APP_ROUTES.includes(pathname);
  const setIsUnpaidRoute = useUnpaidRouteStore((s) => s.setIsUnpaidRoute);
  useEffect(() => {
    setIsUnpaidRoute(isUnpaidRoute);
  }, [isUnpaidRoute, setIsUnpaidRoute]);
  return null;
}

function AppShell({ children }: Readonly<{ children: ReactNode }>) {
  // When the plan already allows the app session (paid or self-host), avoid
  // subscribing AppShell to usePathname() so navigating never re-renders the shell.
  const planAllows = usePlanAllowsAppSession();
  const userId = useCurrentUser()?.user_id;
  const isUnpaidRoute = useUnpaidRouteStore((s) => s.isUnpaidRoute);
  const appSessionEnabled = planAllows || (Boolean(userId) && !isUnpaidRoute);

  return (
    <>
      {!planAllows && Boolean(userId) && <UnpaidRouteWatcher />}
      <AppShellFrame appSessionEnabled={appSessionEnabled}>
        {children}
      </AppShellFrame>
    </>
  );
}

function AppShellFrame({
  children,
  appSessionEnabled,
}: Readonly<{ children: ReactNode; appSessionEnabled: boolean }>) {
  const { isOpen, isMobileOpen, setOpen, setMobileOpen } = useLayoutSidebar();
  const isMobile = useIsMobile();
  const dragRef = useRef<HTMLDivElement>(null);
  const billingEnabled = useDeployment().bills;

  const handleOpenChange = useCallback(
    (open: boolean): void => {
      if (isMobile) {
        setMobileOpen(open);
      } else {
        setOpen(open);
      }
    },
    [isMobile, setMobileOpen, setOpen],
  );

  const openMobileSidebar = useCallback(
    () => setMobileOpen(true),
    [setMobileOpen],
  );
  const closeMobileSidebar = useCallback(
    () => setMobileOpen(false),
    [setMobileOpen],
  );

  // Get the current open state based on mobile/desktop
  const currentOpen = isMobile ? isMobileOpen : isOpen;

  return (
    <>
      <AppShellEffects
        appSessionEnabled={appSessionEnabled}
        billingEnabled={billingEnabled}
      />
      {isMobile && (
        <MobileSidebarSwipe
          target={dragRef}
          onOpen={openMobileSidebar}
          onClose={closeMobileSidebar}
        />
      )}
      {isMobile && isMobileOpen && (
        <MobileSidebarRouteCloser onClose={closeMobileSidebar} />
      )}
      {/* Every app page starts by reading the API: open that connection while the scripts load. */}
      <link rel="preconnect" href={apiOrigin} crossOrigin="use-credentials" />
      <RightSidebarSlotProvider>
        <SidebarProvider
          open={currentOpen}
          onOpenChange={handleOpenChange}
          defaultOpen={!isMobile}
        >
          <div className="relative flex h-screen w-full" ref={dragRef}>
            <SkipToContentLink />
            {appSessionEnabled ? (
              <SidebarLayout>
                <Sidebar />
              </SidebarLayout>
            ) : (
              <UnpaidSidebarGate />
            )}

            <SidebarInset className="flex h-screen min-w-0 w-auto flex-col bg-page">
              {/* Tapping anywhere outside the mobile sidebar dismisses it via
                the Sheet's own modal overlay (see ui/sidebar), so the shell
                needs no click handler of its own here. */}
              <ShellTitleBar
                collapsed={!currentOpen}
                showControls={appSessionEnabled}
              />
              {/* Below the title bar so a visible banner never shifts the
                window controls out of alignment with the traffic lights. */}
              <ImpersonationBanner />
              <StatusBanner />
              {/* SidebarInset is the page's one main landmark. */}
              <div
                id={MAIN_CONTENT_ID}
                className="flex flex-1 flex-col overflow-hidden"
              >
                {/* A page that reads the URL prerenders as this fallback, not as an empty shell. */}
                <Suspense fallback={<SuspenseLoader fullHeight />}>
                  {appSessionEnabled ? (
                    children
                  ) : (
                    <UnpaidPageGate>{children}</UnpaidPageGate>
                  )}
                </Suspense>
              </div>
            </SidebarInset>

            <RightSidebarSlot />
          </div>

          {/* The one Pro upsell modal — non-dismissible when opened by
            enforcement (402 subscription_required), dismissible when the
            user opened it themselves. Nothing to sell where billing is off. */}
          {billingEnabled && <LazyUpgradeModal />}

          {/* Any Connect button that needs a key or a CLI sign-in opens this. */}
          <LazyKeyConnectModal />

          {appSessionEnabled && <PaidShellOverlays />}

          {/* Stands over everything once the API answers 503 MAINTENANCE. */}
          <LazyMaintenanceScreen />
        </SidebarProvider>
      </RightSidebarSlotProvider>
    </>
  );
}
