import type {
  AddIntegrationResponse,
  ConnectIntegrationRequest,
  ConnectIntegrationResponse,
  MyIntegrationItem,
  MyIntegrationsResponse,
} from "@gaia/shared/api/generated";
import { api } from "@/lib/api";

export async function fetchIntegrations(): Promise<MyIntegrationItem[]> {
  const { integrations } =
    await api.get<MyIntegrationsResponse>("/integrations/me");
  return integrations;
}

export const connectIntegration = (
  id: string,
  request: Partial<ConnectIntegrationRequest>,
) =>
  api.post<ConnectIntegrationResponse>(
    `/integrations/connect/${encodeURIComponent(id.toLowerCase())}`,
    { ...request, return_to: "phone" },
  );

/** Add a community integration to the user's own. */
export const addIntegration = (id: string) =>
  api.post<AddIntegrationResponse>(
    `/integrations/public/${encodeURIComponent(id)}/add`,
    { return_to: "phone" },
  );
