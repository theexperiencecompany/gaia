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

export type { IntegrationStatusRecord as IntegrationStatus } from "@shared/types";

/** Where a connect went: this tab is leaving for it, or a browser (desktop app) or its key form opened. */
type SignInStarted = "redirecting" | "opened";

/** `addIntegration`'s result: the API's answer plus the two client-side states. */
export type AddIntegrationOutcome = Omit<AddIntegrationResponse, "status"> & {
  status: AddIntegrationResponse["status"] | SignInStarted | "bearer_required";
};

/** `connectIntegration`'s result: the API's answer plus the client-side redirect. */
export type ConnectIntegrationOutcome = Omit<
  ConnectIntegrationResponse,
  "status"
> & {
  status: ConnectIntegrationResponse["status"] | SignInStarted;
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

export type { KeyCredentials } from "@shared/cards/useInlineConnect";

/** One way to connect an integration, as the server lists them, best first. */
export type ConnectMethod = ConnectorCardInfo["methods"][number];

/** Where a connector's CLI sign-in is, one member per phase. */
export type CliLoginState = NonNullable<
  ApiResponse<"get", "/api/v1/integrations/{integration_id}/cli-login">
>;
