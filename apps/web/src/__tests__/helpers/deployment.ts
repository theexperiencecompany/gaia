import type { DeploymentStatus } from "@shared/api/generated";

/** A self-hosted instance's profile as GET /setup/status returns it, with nothing optional set. */
export function selfhostDeployment(
  overrides: Partial<DeploymentStatus> = {},
): DeploymentStatus {
  return {
    kind: "selfhost",
    bills: false,
    local_code_sandbox: false,
    blob_store: "local",
    gaia_support: false,
    instance_toolkits: true,
    private_network_endpoints: true,
    mcp_server_url: null,
    ...overrides,
  };
}
