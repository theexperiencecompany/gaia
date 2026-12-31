"use client";

import { usePathname } from "next/navigation";
import { useMemo } from "react";
import SuspenseLoader from "@/components/shared/SuspenseLoader";
import { useHeader } from "@/hooks/layout/useHeader";
import { clientLazy } from "@/lib/clientLazy";

const ChatHeader = clientLazy(() => import("./ChatHeader"));
const SettingsHeader = clientLazy(() => import("./SettingsHeader"));
const TodosHeader = clientLazy(
  () => import("./TodosHeader"),
  <SuspenseLoader size="inline" />,
);

export default function HeaderManager() {
  const pathname = usePathname();
  const { header } = useHeader();

  const defaultHeader = useMemo(() => {
    if (pathname.startsWith("/c")) return <ChatHeader />;
    if (pathname.startsWith("/todos")) return <TodosHeader />;
    if (pathname.startsWith("/settings")) return <SettingsHeader />;
    return null;
  }, [pathname]);

  // Memoize the final header to prevent unnecessary re-renders
  const finalHeader = useMemo(
    () => header || defaultHeader,
    [header, defaultHeader],
  );

  return <>{finalHeader}</>;
}
