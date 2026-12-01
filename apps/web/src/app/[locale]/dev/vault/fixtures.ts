import type {
  SecretRequestPreview,
  VaultItemKind,
  VaultItemResponse,
} from "@shared/api/generated";

import type {
  SecretRequestPhase,
  SecretRequestState,
} from "@/features/vault/hooks/useSecretRequest";

const EXPIRES_AT = "2026-12-01T12:30:00Z";

export const LOGIN_REQUEST: SecretRequestPreview = {
  request_id: "req-login",
  kind: "vault_item",
  title: "Add GitHub to your vault",
  purpose: "To sign in to GitHub and star the repo for you",
  site: "github.com",
  icon_url: null,
  fields: [
    {
      name: "username",
      label: "Username or email",
      input: "text",
      placeholder: "you@example.com",
    },
    { name: "secret", label: "Password", input: "secret", placeholder: null },
    {
      name: "totp_seed",
      label: "2FA setup key",
      input: "secret",
      placeholder: "JBSW Y3DP EHPK 3PXP",
    },
  ],
  new_hosts: [],
  expires_at: EXPIRES_AT,
};

/** A login for a long hyphenated host, the title a phone-width page must not break inside. */
export const LONG_HOST_REQUEST: SecretRequestPreview = {
  ...LOGIN_REQUEST,
  request_id: "req-long-host",
  title: "Add my-company-portal.example.com to your vault",
  purpose:
    "To sign in to your company portal and download this month's invoice",
  site: "my-company-portal.example.com",
};

export const API_KEY_REQUEST: SecretRequestPreview = {
  request_id: "req-key",
  kind: "vault_item",
  title: "Add OpenAI API key to your vault",
  purpose: "To run your embedding script in GAIA's code sandbox",
  site: null,
  icon_url: null,
  fields: [
    { name: "secret", label: "API key", input: "secret", placeholder: null },
  ],
  new_hosts: ["api.openai.com"],
  expires_at: EXPIRES_AT,
};

export const CONNECTOR_REQUEST: SecretRequestPreview = {
  request_id: "req-connector",
  kind: "connector_key",
  title: "Connect Resend",
  purpose: "To connect Resend to GAIA",
  site: "resend.com",
  icon_url: "https://www.google.com/s2/favicons?domain=resend.com&sz=256",
  fields: [
    { name: "token", label: "API key", input: "secret", placeholder: "re_..." },
  ],
  new_hosts: [],
  expires_at: EXPIRES_AT,
};

/** A request's state as the hook would hold it, frozen for the gallery. */
export function frozen(
  phase: SecretRequestPhase,
  extra: Partial<Pick<SecretRequestState, "isSaving" | "error">> = {},
): SecretRequestState {
  return {
    phase,
    isSaving: extra.isSaving ?? false,
    error: extra.error ?? null,
    submit: () => undefined,
  };
}

export const ITEMS: VaultItemResponse[] = [
  {
    id: "item-github",
    name: "GitHub",
    kind: "login",
    hosts: ["github.com"],
    has_username: true,
    has_totp: true,
    include_subdomains: false,
    created_at: "2026-11-20T10:00:00Z",
    secret_updated_at: "2026-11-20T10:00:00Z",
    last_used_at: "2026-11-30T18:00:00Z",
    grants: [{ id: 1, host: "github.com", granted_at: "2026-11-21T09:00:00Z" }],
  },
  {
    id: "item-openai",
    name: "OpenAI API key",
    kind: "api_key",
    hosts: [],
    has_username: false,
    has_totp: false,
    include_subdomains: false,
    created_at: "2026-11-25T10:00:00Z",
    secret_updated_at: "2026-11-25T10:00:00Z",
    last_used_at: null,
    grants: [],
  },
  {
    id: "item-note",
    name: "Server recovery codes",
    kind: "note",
    hosts: [],
    has_username: false,
    has_totp: false,
    include_subdomains: false,
    created_at: "2026-11-28T10:00:00Z",
    secret_updated_at: "2026-11-28T10:00:00Z",
    last_used_at: null,
    grants: [],
  },
];

/** The kinds' names as the API's kind specs give them, for rows shown without a fetch. */
export const KIND_LABELS: Record<VaultItemKind, string> = {
  login: "Login",
  api_key: "API key",
  note: "Note",
};
