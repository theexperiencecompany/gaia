import {
  Sidebar,
  SidebarContent,
  SidebarHeader,
} from "@/components/ui/sidebar";
import { Skeleton } from "@/components/ui/skeleton";

const NAV_ROW_KEYS = ["nav-1", "nav-2", "nav-3", "nav-4", "nav-5", "nav-6"];
const CHAT_ROW_KEYS = ["chat-1", "chat-2", "chat-3", "chat-4", "chat-5"];

/** The app's sidebar in the prerendered page, before the browser knows who is signed in. */
export function SidebarSkeleton() {
  return (
    <Sidebar
      variant="sidebar"
      collapsible="offcanvas"
      className="sidebar border-none!"
      aria-hidden="true"
    >
      <SidebarHeader className="pb-0">
        <Skeleton className="ml-3 h-6 w-24 rounded-lg bg-zinc-800" />
      </SidebarHeader>
      <SidebarContent className="flex-1 gap-2 px-3 pt-3">
        {NAV_ROW_KEYS.map((key) => (
          <Skeleton key={key} className="h-6 w-full rounded-lg bg-zinc-800" />
        ))}
        <div className="h-4" />
        {CHAT_ROW_KEYS.map((key) => (
          <Skeleton key={key} className="h-5 w-4/5 rounded-lg bg-zinc-800" />
        ))}
      </SidebarContent>
    </Sidebar>
  );
}
