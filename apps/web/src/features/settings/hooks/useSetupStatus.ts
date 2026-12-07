"use client";

import type { DeploymentStatus, ProviderFeature } from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import {
  type CredentialProvider,
  type ProviderCatalog,
  providersApi,
  type SetupStatus,
} from "@/features/settings/api/providersApi";
import { setupKeys } from "@/features/settings/api/queryKeys";
import { apiOrigin } from "@/lib/api/client";
import { isSelfhostWeb } from "@/lib/selfhost";

/** The one browser read of GET /setup/status; imperative callers pass it to queryClient.fetchQuery. */
export const setupStatusQueryOptions = {
  queryKey: setupKeys.status,
  queryFn: () => providersApi.fetchSetupStatus(),
  staleTime: 30_000,
} as const;

/**
 * Instance setup status (public endpoint). Single shared react-query cache
 * entry for every consumer — the setup wizard, the setup checklist banner, the
 * settings menu/sidebar, the login modal and the providers settings page.
 * Never fetched on hosted GAIA, which mounts no /setup routes.
 */
export function useSetupStatus() {
  return useQuery<SetupStatus>({
    ...setupStatusQueryOptions,
    enabled: isSelfhostWeb(),
  });
}

/** The MCP resource every connected app is pointed at; the API mounts it at its origin's root (RFC 9728). */
const MCP_RESOURCE_PATH = "/mcp";

/** GAIA Cloud's profile; hosted GAIA never serves /setup/status. */
const HOSTED_DEPLOYMENT: DeploymentStatus = {
  kind: "production",
  bills: true,
  local_code_sandbox: false,
  blob_store: "cloudinary",
  gaia_support: true,
  instance_toolkits: false,
  private_network_endpoints: false,
  mcp_server_url: `${apiOrigin}${MCP_RESOURCE_PATH}`,
};

/** A self-hosted instance's baseline profile (ENV=selfhost with nothing optional set). */
const SELFHOST_DEPLOYMENT: DeploymentStatus = {
  kind: "selfhost",
  bills: false,
  local_code_sandbox: false,
  blob_store: "local",
  gaia_support: false,
  instance_toolkits: true,
  private_network_endpoints: true,
  mcp_server_url: null,
};

/**
 * What this deployment does, from GET /setup/status; until it loads, the
 * build's own profile, so hosted and self-host are each right from first paint.
 */
export function useDeployment(): DeploymentStatus {
  const { data } = useSetupStatus();
  if (data) return data.deployment;
  return isSelfhostWeb() ? SELFHOST_DEPLOYMENT : HOSTED_DEPLOYMENT;
}

export function isProviderConfigured(
  status: SetupStatus | undefined,
  key: CredentialProvider,
): boolean {
  return status?.providers?.[key]?.configured === true;
}

/** Whether a saved credential overrides a different one set in the environment. */
export function savedCredentialOverridesEnv(
  status: SetupStatus | undefined,
  key: CredentialProvider,
): boolean {
  return status?.providers?.[key]?.env_shadowed === true;
}

/** Whether a feature works right now, on a saved provider or its built-in engine. */
export function isFeatureWorking(
  status: SetupStatus | undefined,
  feature: ProviderFeature,
): boolean {
  return status?.features[feature]?.working === true;
}

/**
 * Whether this deployment can run a feature at all. Hosted GAIA runs every
 * feature and never fetches setup status; a self-host instance answers from
 * it, and counts a feature unavailable until that status loads.
 */
export function useFeatureAvailable(feature: ProviderFeature): boolean {
  const { data } = useSetupStatus();
  if (!isSelfhostWeb()) return true;
  return data?.features[feature]?.available === true;
}

/**
 * Whether Settings offers a provider's card. Cloudinary does nothing unless
 * the instance stores files there (BLOB_STORE=cloudinary).
 */
export function isProviderOffered(
  status: SetupStatus | undefined,
  key: CredentialProvider,
): boolean {
  return key !== "cloudinary" || status?.deployment.blob_store === "cloudinary";
}

/** The providers that can serve chat, in the catalog's priority order. */
export function chatProviderKeys(
  catalog: ProviderCatalog,
): CredentialProvider[] {
  // The catalog lists exactly the credential-store keys that can serve chat.
  return catalog.llm_provider_keys as CredentialProvider[];
}

/** Whether any chat-capable provider (per the catalog) can serve a request. */
export function isAnyLlmConfigured(
  status: SetupStatus | undefined,
  catalog: ProviderCatalog,
): boolean {
  return chatProviderKeys(catalog).some((key) =>
    isProviderConfigured(status, key),
  );
}
