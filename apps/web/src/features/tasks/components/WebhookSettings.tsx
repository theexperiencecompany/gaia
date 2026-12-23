"use client";

import { InputGroup } from "@heroui/react";
import { Copy01Icon, Tick02Icon } from "@icons";
import { useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import PickMenu from "@/features/tasks/components/PickMenu";
import { Field, TextAction } from "@/features/tasks/components/WhenParts";
import type {
  WebhookSigning,
  WebhookView,
} from "@/features/tasks/model/taskModel.types";
import { ago } from "@/features/tasks/model/watchModel";
import { copyText } from "@/lib/clipboard";

const SIGNING: { id: WebhookSigning; label: string }[] = [
  { id: "none", label: "None" },
  { id: "secret", label: "Shared secret" },
  { id: "stripe", label: "Stripe" },
  { id: "github", label: "GitHub" },
];

/** How long a copy shows its tick. */
const COPIED_MS = 1500;

/** A secret GAIA makes for the sender to sign with; Stripe makes its own. */
const makeSecret = () => `gaia_${crypto.randomUUID().replaceAll("-", "")}`;

/** A read-only value with a copy button at its end, on the editor's 36px field. */
function CopyField({
  label,
  value,
  isMono = false,
}: {
  label: string;
  value: string;
  isMono?: boolean;
}) {
  const [isCopied, setIsCopied] = useState(false);
  return (
    <InputGroup
      className={inputVariants({ variant: "sunken", className: "w-full" })}
    >
      <InputGroup.Input
        aria-label={label}
        readOnly
        value={value}
        onFocus={(event) => event.target.select()}
        className={toneVariants({
          tone: "bright",
          className: isMono ? "font-mono text-[13px]" : "text-sm",
        })}
      />
      <InputGroup.Suffix>
        <GaiaButton
          isIconOnly
          size="sm"
          variant="raised-ghost"
          tone="muted"
          hoverTone="bright"
          aria-label={`Copy ${label.toLowerCase()}`}
          onPress={async () => {
            await copyText(value);
            setIsCopied(true);
            setTimeout(() => setIsCopied(false), COPIED_MS);
          }}
          className="size-7 min-w-7"
        >
          {isCopied ? (
            <Tick02Icon className="size-4" />
          ) : (
            <Copy01Icon className="size-4" />
          )}
        </GaiaButton>
      </InputGroup.Suffix>
    </InputGroup>
  );
}

/**
 * The task's own link, which another app sends to, and how GAIA checks a delivery is
 * really from it. The link comes with the saved task; a secret GAIA makes is shown
 * while it is being set up and never again.
 */
export default function WebhookSettings({
  webhook,
  onChange,
}: {
  webhook: WebhookView;
  onChange: (webhook: WebhookView) => void;
}) {
  const { url, signing, secret, lastReceived } = webhook;
  const isMadeByGaia = signing === "secret" || signing === "github";
  const choose = (next: WebhookSigning) =>
    onChange({
      ...webhook,
      signing: next,
      secret: next === "secret" || next === "github" ? makeSecret() : undefined,
    });

  return (
    <div className="space-y-2">
      {url ? (
        <div>
          <p className="px-1 pb-1.5 text-[13px] text-zinc-500">
            This task's link
          </p>
          <CopyField label="Link" value={url} />
          <p className="px-1 pt-1.5 text-xs text-zinc-500">
            {lastReceived
              ? `Last received ${ago(lastReceived)}.`
              : "Paste it where the other app asks for a webhook URL."}
          </p>
        </div>
      ) : (
        <p className="px-1 text-[13px] leading-5 text-zinc-500">
          The task gets its own link when you save it. Open it again to copy the
          link.
        </p>
      )}
      <Field label="Signature">
        <PickMenu
          label="Signature"
          summary={SIGNING.find((item) => item.id === signing)?.label ?? ""}
          options={SIGNING}
          selected={[signing]}
          isMultiple={false}
          onPick={(id) => {
            const picked = SIGNING.find((item) => item.id === id);
            if (picked && picked.id !== signing) choose(picked.id);
          }}
        />
      </Field>
      {signing === "stripe" && (
        <InputGroup
          className={inputVariants({ variant: "sunken", className: "w-full" })}
        >
          <InputGroup.Input
            aria-label="Stripe signing secret"
            type="password"
            value={secret ?? ""}
            onChange={(event) =>
              onChange({ ...webhook, secret: event.target.value })
            }
            placeholder="Paste Stripe's signing secret"
            className={inputVariants({
              placeholder: "subtle",
              className: toneVariants({ tone: "white", className: "text-sm" }),
            })}
          />
        </InputGroup>
      )}
      {isMadeByGaia && !secret && (
        <Field label="Secret">
          <TextAction
            onPress={() => onChange({ ...webhook, secret: makeSecret() })}
          >
            Hidden. Make a new one
          </TextAction>
        </Field>
      )}
      {isMadeByGaia && secret && (
        <>
          <CopyField label="Secret" value={secret} isMono />
          <p className="px-1 text-xs text-zinc-500">
            {signing === "github"
              ? "Paste it into the webhook's Secret in GitHub. GAIA won't show it again."
              : "Give it to the sender. GAIA won't show it again."}
          </p>
        </>
      )}
    </div>
  );
}
