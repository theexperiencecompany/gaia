import type {
  AddIntegrationResponse,
  CommunityListResponse,
  ConnectHandbackResponse,
  ConnectIntegrationRequest,
  ConnectIntegrationResponse,
  IntegrationAccountsResponse,
  IntegrationToolsResponse,
  MyIntegrationItem,
  MyIntegrationsResponse,
  PublicIntegrationDetailResponse,
  UpdateIntegrationAccountRequest,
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

/** Finish a sign-in this app started, with the code its last page handed back. */
export const finishConnect = (code: string) =>
  api.post<ConnectHandbackResponse>("/integrations/connect-handback", { code });

/** Add a community integration to the user's own. */
export const addIntegration = (id: string, bearerToken?: string) =>
  api.post<AddIntegrationResponse>(
    `/integrations/public/${encodeURIComponent(id)}/add`,
    { bearer_token: bearerToken, return_to: "phone" },
  );

const path = (id: string) => `/integrations/${encodeURIComponent(id)}`;
const accountPath = (id: string, accountId: string) =>
  `${path(id)}/accounts/${encodeURIComponent(accountId)}`;

/** Disconnect an integration; one the user made is deleted. */
export const removeIntegration = (id: string) => api.delete(path(id));

export const fetchTools = (id: string) =>
  api.get<IntegrationToolsResponse>(`${path(id)}/tools`);

export const accountsApi = {
  fetch: (id: string) =>
    api.get<IntegrationAccountsResponse>(`${path(id)}/accounts`),
  update: (
    id: string,
    accountId: string,
    change: UpdateIntegrationAccountRequest,
  ) =>
    api.patch<IntegrationAccountsResponse>(accountPath(id, accountId), change),
  /** The last account out disconnects the integration. */
  remove: (id: string, accountId: string) =>
    api.delete<IntegrationAccountsResponse>(accountPath(id, accountId)),
};

const COMMUNITY_PAGE_SIZE = 20;

export function fetchCommunity(query: {
  search: string;
  category: string;
  offset: number;
}) {
  const params = new URLSearchParams({
    category: query.category,
    limit: String(COMMUNITY_PAGE_SIZE),
    offset: String(query.offset),
  });
  if (query.search) params.set("search", query.search);
  return api.get<CommunityListResponse>(`/integrations/community?${params}`);
}

export const fetchPublicIntegration = (slug: string) =>
  api.get<PublicIntegrationDetailResponse>(
    `/integrations/public/${encodeURIComponent(slug)}`,
  );
