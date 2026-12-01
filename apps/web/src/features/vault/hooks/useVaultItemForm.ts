import type {
  CreateVaultItemRequest,
  UpdateVaultItemRequest,
  VaultItemKind,
  VaultItemResponse,
  VaultKindSpec,
} from "@shared/api/generated";
import { useState } from "react";

type Values = Record<string, string>;

const SITE_FIELD = "site";

function initialValues(item: VaultItemResponse | null): Values {
  return item ? { name: item.name, site: item.hosts[0] ?? "" } : {};
}

function hostsOf(values: Values): string[] {
  const site = values.site?.trim();
  return site ? [site] : [];
}

/** The add-or-replace form's state: a new item fills every required field; an edit keeps blank values. */
export function useVaultItemForm(
  item: VaultItemResponse | null,
  kinds: VaultKindSpec[],
) {
  const [kind, setKind] = useState<VaultItemKind>(item?.kind ?? "login");
  const [values, setValues] = useState<Values>(() => initialValues(item));
  const [includeSubdomains, setIncludeSubdomains] = useState(
    item?.include_subdomains ?? false,
  );
  const fields = kinds.find((spec) => spec.kind === kind)?.fields ?? [];
  const hasSite = fields.some(({ field }) => field.name === SITE_FIELD);
  const hosts = hostsOf(values);
  const isComplete =
    fields.length > 0 &&
    fields.every(
      ({ field, required, holds_value }) =>
        !required ||
        Boolean(values[field.name]?.trim()) ||
        (item !== null && holds_value),
    );

  /** A new item's request from the form, every value as the user typed it. */
  const createRequest = (): CreateVaultItemRequest => ({
    kind,
    name: values.name.trim(),
    hosts,
    include_subdomains: hosts.length > 0 && includeSubdomains,
    username: values.username?.trim() || null,
    secret: values.secret,
    totp_seed: values.totp_seed?.trim() || null,
  });

  /** An existing item's change: its name and site, and only the values the user retyped. */
  const updateRequest = (): UpdateVaultItemRequest => {
    const body: UpdateVaultItemRequest = { name: values.name.trim() };
    if (hasSite) {
      body.hosts = hosts;
      body.include_subdomains = hosts.length > 0 && includeSubdomains;
    }
    if (values.username) body.username = values.username.trim();
    if (values.secret) body.secret = values.secret;
    if (values.totp_seed) body.totp_seed = values.totp_seed.trim();
    return body;
  };

  return {
    kind,
    kinds,
    setKind: (next: VaultItemKind) => {
      setKind(next);
      setValues((current) => ({ name: current.name ?? "" }));
      setIncludeSubdomains(false);
    },
    fields,
    values,
    setValue: (name: string, value: string) =>
      setValues((current) => ({ ...current, [name]: value })),
    /** The subdomain opt-in shows once the item names a site. */
    canIncludeSubdomains: hasSite && hosts.length > 0,
    includeSubdomains,
    setIncludeSubdomains,
    isComplete,
    createRequest,
    updateRequest,
  };
}
