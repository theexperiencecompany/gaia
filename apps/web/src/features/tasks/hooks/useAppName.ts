"use client";

import { useCallback } from "react";

import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";

/** Reads an app's name as the integrations page spells it, by its id. */
export function useAppName(): (id: string) => string {
  const { integrations } = useIntegrations();
  return useCallback(
    (id) => integrations.find((app) => app.id === id)?.name ?? id,
    [integrations],
  );
}
