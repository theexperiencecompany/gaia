"use client";

import { Suspense, useMemo } from "react";
import SuspenseLoader from "@/components/shared/SuspenseLoader";
import { useHeader } from "@/hooks/layout/useHeader";
import { usePathname } from "@/i18n/navigation";

import ChatHeader from "./ChatHeader";
import SettingsHeader from "./SettingsHeader";
import TodosHeader from "./TodosHeader";

export default function HeaderManager() {
  const pathname = usePathname();
  const { header } = useHeader();

  const defaultHeader = useMemo(() => {
    if (pathname.startsWith("/c")) return <ChatHeader />;
    if (pathname.startsWith("/todos"))
      return (
        <Suspense fallback={<SuspenseLoader size="inline" />}>
          <TodosHeader />
        </Suspense>
      );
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
