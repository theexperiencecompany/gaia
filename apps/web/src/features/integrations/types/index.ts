/**
 * Integration types the API does not describe: client-side states and stream
 * frames. A catalog entry is the generated `MyIntegrationItem`.
 */

import type {
  AddIntegrationResponse,
  CommunityIntegrationItem,
  CommunityListResponse,
  ConnectIntegrationRequest,
  ConnectIntegrationResponse,
  ConnectorCardInfo,
  PublicIntegrationDetailResponse,
} from "@shared/api/generated";
import type { ApiResponse } from "@/lib/api/typed.types";

export type {
  CreateCustomIntegrationRequest,
  CreateCustomIntegrationResponse,
} from "@shared/api/generated";

export type {
  IntegrationConnectionData,
  IntegrationStatusRecord as IntegrationStatus,
} from "@shared/types";

/** `addIntegration`'s result: the API's answer plus the two client-side states. */
export type AddIntegrationOutcome = Omit<AddIntegrationResponse, "status"> & {
  status: AddIntegrationResponse["status"] | "redirecting" | "bearer_required";
};

/** `connectIntegration`'s result: the API's answer plus the client-side redirect. */
export type ConnectIntegrationOutcome = Omit<
  ConnectIntegrationResponse,
  "status"
> & {
  status: ConnectIntegrationResponse["status"] | "redirecting";
};

/**
 * Community/Public Marketplace Types
 */

/** A marketplace card; `source` is set client-side to tell native from community. */
export type CommunityIntegration = CommunityIntegrationItem & {
  source?: "platform" | "custom";
};

export type CommunityIntegrationsResponse = CommunityListResponse;

export type PublicIntegrationResponse = PublicIntegrationDetailResponse;

/** How a connect starts: the request body without its redirect path, which the client fills in. */
export type IntegrationConnectOptions = Omit<
  ConnectIntegrationRequest,
  "redirect_path"
>;

/** What a key connect sends: an MCP server's one token, or a connector's fields by name. */
export type KeyCredentials = Pick<
  ConnectIntegrationRequest,
  "bearer_token" | "connector_fields"
>;

/** One way a connector connects, as its card lists them, best first. */
export type ConnectMethod = ConnectorCardInfo["methods"][number];

/** Where a connector's CLI sign-in is, one member per phase. */
export type CliLoginState = NonNullable<
  ApiResponse<"get", "/api/v1/integrations/{integration_id}/cli-login">
>;
