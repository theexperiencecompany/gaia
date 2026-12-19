import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { api, getApiOrigin } from "@/lib/api";
import type {
  Integration,
  IntegrationCategoryValue,
  MyIntegrationItem,
  MyIntegrationsResponse,
} from "../types";

WebBrowser.maybeCompleteAuthSession();

function toIntegration(item: MyIntegrationItem): Integration {
  return {
    id: item.id,
    name: item.name,
    description: item.description,
    category: (item.category || "other") as IntegrationCategoryValue,
    status: item.status,
    slug: item.slug ?? item.id,
    isFeatured: item.isFeatured,
    displayPriority: item.displayPriority,
    available: item.available,
    managedBy: item.managedBy,
    source: item.source,
    requiresAuth: item.requiresAuth,
    authType: item.authType ?? undefined,
    iconUrl: item.iconUrl ?? undefined,
    isPublic: item.isPublic ?? undefined,
    createdBy: item.createdBy ?? undefined,
    creator: item.creator ?? undefined,
  };
}

export async function fetchIntegrations(): Promise<Integration[]> {
  try {
    const response = await api.get<MyIntegrationsResponse>("/integrations/me");
    return (response.integrations ?? []).map(toIntegration);
  } catch {
    return [];
  }
}

export interface ConnectIntegrationResult {
  success: boolean;
  cancelled?: boolean;
  error?: string;
  status?: string;
  toolsCount?: number;
}

export async function connectIntegration(
  integrationId: string,
): Promise<ConnectIntegrationResult> {
  try {
    const redirectUri = Linking.createURL("integrations/callback");
    const authUrl = `${getApiOrigin()}/api/v1/integrations/login/${encodeURIComponent(integrationId)}?redirect_path=${encodeURIComponent(redirectUri)}`;
    const result = await WebBrowser.openAuthSessionAsync(authUrl, redirectUri);
    if (result.type === "success")
      return { success: true, status: "connected" };
    if (result.type === "cancel") return { success: false, cancelled: true };
    return { success: false, error: "Authentication failed" };
  } catch (error) {
    return {
      success: false,
      error: error instanceof Error ? error.message : "Connection failed",
    };
  }
}

export async function connectIntegrationWithToken(
  integrationId: string,
  bearerToken: string,
): Promise<ConnectIntegrationResult> {
  try {
    await api.post(`/integrations/${encodeURIComponent(integrationId)}/token`, {
      bearer_token: bearerToken,
    });
    return { success: true, status: "connected" };
  } catch (error) {
    return {
      success: false,
      error: error instanceof Error ? error.message : "Connection failed",
    };
  }
}

export async function disconnectIntegration(
  integrationId: string,
): Promise<boolean> {
  try {
    await api.delete(`/integrations/${encodeURIComponent(integrationId)}`);
    return true;
  } catch {
    return false;
  }
}

export async function addPublicIntegration(
  slug: string,
  bearerToken?: string,
): Promise<{
  status: string;
  integrationId: string;
  name: string;
  message: string;
  toolsCount?: number;
}> {
  return api.post(`/integrations/public/${encodeURIComponent(slug)}/add`, {
    bearer_token: bearerToken,
  });
}
