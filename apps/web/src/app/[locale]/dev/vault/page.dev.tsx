"use client";

import type { SecretRequestPreview } from "@shared/api/generated";
import type { JSX, ReactNode } from "react";

import { LinkPagePanel } from "@/components/shared/LinkPagePanel";
import { SecretLinkView } from "@/features/vault/components/SecretLinkView";
import { SecretRequestCardView } from "@/features/vault/components/SecretRequestCardView";
import { VaultItemRow } from "@/features/vault/components/VaultItemRow";
import type { SecretRequestState } from "@/features/vault/hooks/useSecretRequest";

import {
  API_KEY_REQUEST,
  CONNECTOR_REQUEST,
  frozen,
  ITEMS,
  KIND_LABELS,
  LOGIN_REQUEST,
  LONG_HOST_REQUEST,
} from "./fixtures";

const REFUSED = "Resend refused this key, so check you copied all of it.";

const STATES: Array<{
  name: string;
  preview: SecretRequestPreview;
  state: SecretRequestState;
}> = [
  {
    name: "login / ready",
    preview: LOGIN_REQUEST,
    state: frozen({ kind: "ready", preview: LOGIN_REQUEST }),
  },
  {
    name: "login / long host",
    preview: LONG_HOST_REQUEST,
    state: frozen({ kind: "ready", preview: LONG_HOST_REQUEST }),
  },
  {
    name: "api key / ready",
    preview: API_KEY_REQUEST,
    state: frozen({ kind: "ready", preview: API_KEY_REQUEST }),
  },
  {
    name: "connector key / refused",
    preview: CONNECTOR_REQUEST,
    state: frozen(
      { kind: "ready", preview: CONNECTOR_REQUEST },
      { error: REFUSED },
    ),
  },
  {
    name: "login / saving",
    preview: LOGIN_REQUEST,
    state: frozen(
      { kind: "ready", preview: LOGIN_REQUEST },
      { isSaving: true },
    ),
  },
  {
    name: "login / saved",
    preview: LOGIN_REQUEST,
    state: frozen({ kind: "saved", preview: LOGIN_REQUEST }),
  },
  {
    name: "expired",
    preview: LOGIN_REQUEST,
    state: frozen({ kind: "expired" }),
  },
  {
    name: "signed out",
    preview: LOGIN_REQUEST,
    state: frozen({ kind: "signin" }),
  },
  {
    name: "loading",
    preview: LOGIN_REQUEST,
    state: frozen({ kind: "loading" }),
  },
];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="py-8">
      <h2 className="mb-4 text-lg font-medium">{title}</h2>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">{children}</div>
    </section>
  );
}

function Cell({ name, children }: { name: string; children: ReactNode }) {
  return (
    <figure className="flex min-w-0 flex-col gap-2">
      <figcaption className="font-mono text-[11px] text-zinc-500">
        {name}
      </figcaption>
      {children}
    </figure>
  );
}

export default function VaultGalleryPage(): JSX.Element {
  return (
    <div className="h-screen overflow-y-auto bg-primary-bg text-zinc-100">
      <div className="mx-auto max-w-6xl divide-y divide-zinc-800 px-8 py-8">
        <header className="pb-6">
          <h1 className="text-2xl font-semibold">Vault surfaces</h1>
          <p className="mt-2 text-sm text-zinc-400">
            The secret-request chat card, the short-link page and the settings
            rows, in each state, rendered by the real components from frozen
            fixtures.
          </p>
        </header>
        <Section title="Short-link page">
          {STATES.map(({ name, state }) => (
            <Cell key={name} name={name}>
              <LinkPagePanel>
                <SecretLinkView state={state} returnPath="/secret/demo" />
              </LinkPagePanel>
            </Cell>
          ))}
        </Section>
        <Section title="Chat card">
          {STATES.map(({ name, preview, state }) => (
            <Cell key={name} name={name}>
              <SecretRequestCardView streamed={preview} state={state} />
            </Cell>
          ))}
        </Section>
        <Section title="Settings rows">
          {ITEMS.map((item) => (
            <Cell key={item.id} name={item.kind}>
              <VaultItemRow
                item={item}
                kindLabel={KIND_LABELS[item.kind]}
                onEdit={() => undefined}
                onDelete={() => undefined}
                onRevoke={() => undefined}
                revokingId={null}
              />
            </Cell>
          ))}
        </Section>
      </div>
    </div>
  );
}
