import { Kbd } from "@heroui/react";
import { SidebarLeft01Icon, SidebarRight01Icon } from "@icons";
import type { ReactNode } from "react";
import { SidebarHeaderButton } from "@/components/layout/headers/SidebarHeaderButton";
import ContactSupport from "@/components/layout/sidebar/ContactSupport";
import { DesktopUpdateButton } from "@/components/layout/sidebar/DesktopUpdateButton";
import SidebarTopButtons from "@/components/layout/sidebar/SidebarTopButtons";
import UserContainer from "@/components/layout/sidebar/UserContainer";
import { LogoWithContextMenu } from "@/components/shared/LogoWithContextMenu";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarHeader,
  useSidebar,
} from "@/components/ui/sidebar";
import { WhatsNewCard } from "@/features/whats-new/components/WhatsNewCard";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { useElectron } from "@/hooks/useElectron";
import { track } from "@/lib/analytics";
import { cn } from "@/lib/utils";

interface SidebarLayoutProps {
  children: ReactNode;
}

interface CustomSidebarTriggerProps {
  className?: string;
}

// Custom SidebarTrigger with dynamic icons
export const CustomSidebarTrigger = ({
  className,
}: CustomSidebarTriggerProps) => {
  const { open, toggleSidebar } = useSidebar();
  const { isMac } = usePlatform();

  const handleToggle = () => {
    track(open ? "ui:sidebar_collapsed" : "ui:sidebar_expanded", {});
    toggleSidebar();
  };

  return (
    <SidebarHeaderButton
      onClick={handleToggle}
      aria-label="Toggle Sidebar"
      className={className}
      tooltip={
        <span className="flex items-center gap-2 text-xs">
          {open ? "Collapse Sidebar" : "Open Sidebar"}
          <div>
            <Kbd className="text-xs rounded-md">{isMac ? "⌘" : "Ctrl"}</Kbd>
            <Kbd className="text-xs rounded-md">B</Kbd>
          </div>
        </span>
      }
    >
      {open ? (
        <SidebarLeft01Icon className="max-h-5 min-h-5 max-w-5 min-w-5 text-zinc-500 transition group-hover/btn:text-accent" />
      ) : (
        <SidebarRight01Icon className="max-h-5 min-h-5 max-w-5 min-w-5 text-zinc-500 transition group-hover/btn:text-accent" />
      )}
    </SidebarHeaderButton>
  );
};

export default function SidebarLayout({
  children,
}: Readonly<SidebarLayoutProps>) {
  const { isElectron } = useElectron();
  const { isMac } = usePlatform();

  return (
    <Sidebar
      variant="sidebar"
      collapsible="offcanvas"
      className="sidebar border-none!"
    >
      {/* In the desktop app the window chrome owns the top-left corner:
          no logo, and on macOS extra top padding clears the traffic
          lights (hiddenInset title bar, lights at y=16). The empty strip
          is part of the title bar too — the sidebar slides under the
          content header, so without this the top-left corner is a drag
          dead zone whenever the sidebar is expanded. */}
      <SidebarHeader
        className={cn("pb-0", isElectron && isMac && "pt-10 electron-drag")}
      >
        {isElectron ? (
          <DesktopUpdateButton />
        ) : (
          <div className="flex items-center justify-between">
            <LogoWithContextMenu className="group ml-2 flex items-center gap-2 px-1" />
          </div>
        )}
      </SidebarHeader>

      <SidebarContent className="flex-1 px-1">
        <SidebarGroup>
          <SidebarGroupContent className="space-y-1 overflow-hidden">
            <SidebarTopButtons />
            {children}
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>

      <SidebarFooter className="relative z-[4] p-2 px-3 pb-3">
        <WhatsNewCard />
        <ContactSupport />
        <UserContainer />
      </SidebarFooter>
    </Sidebar>
  );
}
