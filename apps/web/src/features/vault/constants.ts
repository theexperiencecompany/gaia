import type { CredentialField, VaultItemKind } from "@shared/api/generated";

/** What each kind is called on screen. */
export const VAULT_KIND_LABELS: Record<VaultItemKind, string> = {
  login: "Login",
  api_key: "API key",
  note: "Note",
};

export const VAULT_KINDS: VaultItemKind[] = ["login", "api_key", "note"];

/** A field of the settings form, and whether a new item of the kind must fill it. */
export interface VaultFormField {
  field: CredentialField;
  required: boolean;
}

const NAME: CredentialField = {
  name: "name",
  label: "Name",
  input: "text",
  placeholder: "GitHub",
};
const SITE: CredentialField = {
  name: "site",
  label: "Site",
  input: "text",
  placeholder: "github.com",
};
const USERNAME: CredentialField = {
  name: "username",
  label: "Username or email",
  input: "text",
};

/** The form's fields per kind, in order. The API checks the same rules and says what is wrong. */
export const VAULT_FORM_FIELDS: Record<VaultItemKind, VaultFormField[]> = {
  login: [
    { field: NAME, required: true },
    { field: SITE, required: true },
    { field: USERNAME, required: false },
    {
      field: { name: "secret", label: "Password", input: "secret" },
      required: true,
    },
    {
      field: {
        name: "totp_seed",
        label: "2FA setup key (optional)",
        input: "secret",
        placeholder: "JBSW Y3DP EHPK 3PXP",
      },
      required: false,
    },
  ],
  api_key: [
    { field: NAME, required: true },
    {
      field: {
        ...SITE,
        label: "Only for this site (optional)",
        placeholder: "api.openai.com",
      },
      required: false,
    },
    {
      field: { name: "secret", label: "API key", input: "secret" },
      required: true,
    },
  ],
  note: [
    { field: NAME, required: true },
    { field: { name: "secret", label: "Note", input: "file" }, required: true },
  ],
};

/** Fields that hold a value: on an existing item, an empty one keeps what is stored. */
export const VAULT_VALUE_FIELDS = new Set(["username", "secret", "totp_seed"]);
