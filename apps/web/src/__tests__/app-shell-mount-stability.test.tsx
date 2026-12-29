// @vitest-environment jsdom
/**
 * Guardrail: the authenticated app shell must never remount mid-boot when the
 * user's subscription entitlement settles (unknown -> entitled), and must not
 * unmount/remount children across in-app route transitions.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { type ReactNode, useEffect, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let mockPlanAllows = false;
let mockPathname = "/c";
let childMounts = 0;

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));
vi.mock("next/dynamic", () => ({
  default: () => () => null,
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ user_id: "507f1f77bcf86cd799439011" }),
}));
vi.mock("@/features/auth/hooks/useFetchUser", () => ({
  default: () => undefined,
}));
vi.mock("@/features/auth/hooks/useOnboardingGuard", () => ({
  useOnboardingGuard: () => undefined,
}));
vi.mock("@/features/pricing/hooks/useEntitlement", () => ({
  usePlanAllowsAppSession: () => mockPlanAllows,
}));
vi.mock("@/features/pricing/hooks/useClearPaywallWhenPaid", () => ({
  useClearPaywallWhenPaid: () => undefined,
}));
vi.mock("@/features/settings/hooks/useSetupStatus", () => ({
  useDeployment: () => ({ bills: true, kind: "cloud" }),
}));
vi.mock("@/hooks/ui/useMobile", () => ({
  useIsMobile: () => false,
}));
vi.mock("@/hooks/ui/usePlatform", () => ({
  usePlatform: () => ({ isMac: true, modifierKeyName: "⌘" }),
}));
vi.mock("@/hooks/useBackgroundSync", () => ({
  useBackgroundSync: () => undefined,
}));
vi.mock("@/hooks/useElectron", () => ({
  useElectron: () => ({ isElectron: false }),
}));
vi.mock("@/hooks/useOwnDeviceChats", () => ({
  useOwnDeviceChats: () => undefined,
}));
vi.mock("@/stores/chatStore", () => ({
  useChatStoreSync: () => undefined,
}));
vi.mock("@/stores/layoutStore", () => ({
  useLayoutSidebar: () => ({
    isOpen: true,
    isMobileOpen: false,
    setOpen: vi.fn(),
    setMobileOpen: vi.fn(),
  }),
}));
vi.mock("@/stores/keyConnectStore", () => ({
  useKeyConnectStore: (
    selector: (s: { isOpen: boolean; integration: null }) => unknown,
  ) => selector({ isOpen: false, integration: null }),
}));
vi.mock("@/stores/maintenanceStore", () => ({
  useMaintenanceStore: (selector: (s: { active: boolean }) => unknown) =>
    selector({ active: false }),
}));
vi.mock("@/stores/upgradeModalStore", () => ({
  useUpgradeModalStore: (selector: (s: { open: boolean }) => unknown) =>
    selector({ open: false }),
}));
vi.mock("@/layouts/ProvidersLayout", () => ({
  default: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/layouts/SidebarLayout", () => ({
  default: ({ children }: { children: ReactNode }) => <aside>{children}</aside>,
  CustomSidebarTrigger: () => null,
}));
vi.mock("@/layouts/SidebarSkeleton", () => ({
  SidebarSkeleton: () => null,
}));
vi.mock("@/components/layout/headers/HeaderManager", () => ({
  default: () => null,
}));
vi.mock("@/components/layout/StatusBanner", () => ({
  default: () => null,
}));
vi.mock("@/components/layout/sidebar/MainSidebar", () => ({
  default: () => null,
}));
vi.mock("@/components/layout/sidebar/RightSidebarSlot", () => ({
  default: () => null,
  RightSidebarSlotProvider: ({ children }: { children: ReactNode }) => (
    <>{children}</>
  ),
}));
vi.mock("@/components/layouts/PaidShellOverlays", () => ({
  PaidShellOverlays: () => null,
}));
vi.mock("@/components/navigation/SkipToContentLink", () => ({
  MAIN_CONTENT_ID: "main-content",
  SkipToContentLink: () => null,
}));
vi.mock("@/components/ui/sidebar", () => ({
  SidebarProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  SidebarInset: ({ children }: { children: ReactNode }) => (
    <main>{children}</main>
  ),
}));
vi.mock("@/components/ui/Toaster", () => ({
  Toaster: () => null,
}));
vi.mock("@/features/auth/components/ImpersonationBanner", () => ({
  ImpersonationBanner: () => null,
}));
vi.mock("@/features/first-steps", () => ({
  FirstStepsMenu: () => null,
}));

const { MainLayoutShell } = await import(
  "@/components/layouts/MainLayoutShell"
);

function recordChildMount(): number {
  childMounts += 1;
  return childMounts;
}

function MountCounter() {
  const [mountId] = useState(recordChildMount);
  useEffect(() => undefined, []);
  return <div data-testid="mount-id">mount {mountId}</div>;
}

beforeEach(() => {
  mockPlanAllows = false;
  mockPathname = "/c";
  childMounts = 0;
  window.history.replaceState({}, "", "/c");
});

afterEach(() => {
  cleanup();
});

describe("MainLayoutShell mount stability", () => {
  it("never remounts the app tree when entitlement settles from unknown to entitled", () => {
    const { rerender } = render(
      <MainLayoutShell>
        <MountCounter />
      </MainLayoutShell>,
    );
    expect(screen.getByTestId("mount-id").textContent).toBe("mount 1");

    // Subscription status resolves -> planAllows flips false -> true
    mockPlanAllows = true;
    rerender(
      <MainLayoutShell>
        <MountCounter />
      </MainLayoutShell>,
    );
    expect(screen.getByTestId("mount-id").textContent).toBe("mount 1");

    // Subsequent in-app navigations also keep the shell mounted once
    mockPathname = "/todos";
    rerender(
      <MainLayoutShell>
        <MountCounter />
      </MainLayoutShell>,
    );
    expect(screen.getByTestId("mount-id").textContent).toBe("mount 1");
  });
});
