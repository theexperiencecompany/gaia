import type {
  CreateVaultItemRequest,
  UpdateVaultItemRequest,
  VaultItemKind,
  VaultItemResponse,
} from "@shared/api/generated";
import { useState } from "react";

import { VAULT_FORM_FIELDS, VAULT_VALUE_FIELDS } from "../constants";

type Values = Record<string, string>;

function initialValues(item: VaultItemResponse | null): Values {
  return item ? { name: item.name, site: item.hosts[0] ?? "" } : {};
}

/** A new item's request from the form, every value as the user typed it. */
function toCreate(kind: VaultItemKind, values: Values): CreateVaultItemRequest {
  const site = values.site?.trim();
  return {
    kind,
    name: values.name.trim(),
    hosts: site ? [site] : [],
    username: values.username?.trim() || null,
    secret: values.secret,
    totp_seed: values.totp_seed?.trim() || null,
  };
}

/** An existing item's change: its name and site, and only the values the user retyped. */
function toUpdate(
  item: VaultItemResponse,
  values: Values,
): UpdateVaultItemRequest {
  const site = values.site?.trim();
  const body: UpdateVaultItemRequest = { name: values.name.trim() };
  if (item.kind !== "note") body.hosts = site ? [site] : [];
  if (values.username) body.username = values.username.trim();
  if (values.secret) body.secret = values.secret;
  if (values.totp_seed) body.totp_seed = values.totp_seed.trim();
  return body;
}

/** The add-or-replace form's state: a new item fills every required field; an edit keeps blank values. */
export function useVaultItemForm(item: VaultItemResponse | null) {
  const [kind, setKind] = useState<VaultItemKind>(item?.kind ?? "login");
  const [values, setValues] = useState<Values>(() => initialValues(item));
  const fields = VAULT_FORM_FIELDS[kind];
  const isComplete = fields.every(
    ({ field, required }) =>
      !required ||
      Boolean(values[field.name]?.trim()) ||
      (item !== null && VAULT_VALUE_FIELDS.has(field.name)),
  );

  return {
    kind,
    setKind: (next: VaultItemKind) => {
      setKind(next);
      setValues((current) => ({ name: current.name ?? "" }));
    },
    fields,
    values,
    setValue: (name: string, value: string) =>
      setValues((current) => ({ ...current, [name]: value })),
    isComplete,
    createRequest: () => toCreate(kind, values),
    updateRequest: (existing: VaultItemResponse) => toUpdate(existing, values),
  };
}
