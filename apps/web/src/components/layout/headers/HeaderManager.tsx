"use client";

import { useMemo } from "react";

import { useHeader } from "@/hooks/layout/useHeader";
import { usePathname } from "@/i18n/navigation";

import CalendarHeader from "./CalendarHeader";
import ChatHeader from "./ChatHeader";
import SettingsHeader from "./SettingsHeader";

export default function HeaderManager() {
  const pathname = usePathname();
  const { header } = useHeader();

  const defaultHeader = useMemo(() => {
    if (pathname.startsWith("/calendar")) return <CalendarHeader />;
    if (pathname.startsWith("/c")) return <ChatHeader />;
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
