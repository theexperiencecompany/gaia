import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import {
  integrationToolEntries,
  isSettingUpTools,
} from "@gaia/shared/integrations";
import { useQuery } from "@tanstack/react-query";
import { fetchTools } from "../api/integrations-api";
import { INTEGRATIONS_QUERY } from "./useIntegrations";

const SETUP_CHECK_MS = 3000;

/** What GAIA can do with an integration; one just connected is asked about until its tools are in. */
export function useIntegrationTools(integration: MyIntegrationItem) {
  const { id, name, status, toolsSetup } = integration;
  const isSettingUp = isSettingUpTools(integration);
  useQuery({
    ...INTEGRATIONS_QUERY,
    enabled: isSettingUp,
    refetchInterval: SETUP_CHECK_MS,
  });
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["integrations", id, "tools", status, toolsSetup],
    queryFn: () => fetchTools(id),
  });
  const tools = integrationToolEntries(data?.tools ?? [], name);
  return {
    tools,
    isSettingUp,
    isLoading: tools.length === 0 && (isPending || isSettingUp),
    isError,
    refetch,
  };
}
