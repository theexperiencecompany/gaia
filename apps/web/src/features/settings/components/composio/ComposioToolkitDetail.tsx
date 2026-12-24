"use client";

import {
  Chip,
  Description,
  Input,
  Label,
  Skeleton,
  TextField,
} from "@heroui/react";
import { CheckmarkCircle02Icon, Delete02Icon, Link01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import type {
  ComposioCatalogEntry,
  ComposioToolkitDetailResponse,
} from "@/features/settings/api/composioSetupApi";
import {
  useComposioToolkit,
  useComposioToolkitActions,
} from "@/features/settings/hooks/useComposioToolkits";

interface ComposioToolkitDetailProps {
  slug: string;
}

/** What enabling one toolkit takes, and the button that does it. */
export function ComposioToolkitDetail({
  slug,
}: Readonly<ComposioToolkitDetailProps>) {
  const { data: detail, isLoading, error } = useComposioToolkit(slug);
  const [values, setValues] = useState<Record<string, string>>({});

  if (isLoading) {
    return (
      <div className="flex flex-col gap-3">
        <Skeleton className="h-12 w-full rounded-2xl" />
        <Skeleton className="h-24 w-full rounded-2xl" />
      </div>
    );
  }
  if (error || !detail) {
    return (
      <p className="text-sm text-ink-muted">
        Couldn&apos;t load this toolkit from Composio.
      </p>
    );
  }

  const { toolkit } = detail;
  const missing = detail.fields.some(
    (field) => field.required && !values[field.name]?.trim(),
  );
  const canEnable =
    detail.auth_scheme !== null &&
    (toolkit.status === "available" ||
      (toolkit.status === "built_in" && !toolkit.set_up));

  return (
    <div className="flex flex-col gap-4">
      <ToolkitHeader toolkit={toolkit} />

      <p className="text-sm text-ink-muted">{toolkit.description}</p>

      <div
        className={surfaceVariants({
          tone: "panel",
          size: "sm",
          className: "text-sm text-ink-muted",
        })}
      >
        {authSetupNote(detail)}
        {toolkit.status !== "built_in" && detail.auth_scheme !== null && (
          <span className="mt-2 block text-ink-faint">
            Added from the Composio catalog, so its events can&apos;t start a
            task; tasks can still use its tools.
          </span>
        )}
      </div>

      {canEnable &&
        detail.fields.map((field) => (
          <TextField
            className={fieldVariants({
              labelPlacement: "inside",
              className: inputVariants({ size: "sm" }),
            })}
            key={field.name}
            isRequired={field.required}
            type={field.is_secret ? "password" : "text"}
            value={values[field.name] ?? ""}
            onChange={(value) =>
              setValues((current) => ({ ...current, [field.name]: value }))
            }
          >
            <Label>{field.display_name}</Label>
            <Input />
            <Description>{field.description}</Description>
          </TextField>
        ))}

      <ToolkitActions
        slug={slug}
        toolkit={toolkit}
        credentials={values}
        canSubmit={canEnable && !missing}
      />
    </div>
  );
}

/** How users will sign in once the toolkit is enabled, and what the admin must provide. */
function authSetupNote(detail: ComposioToolkitDetailResponse): string {
  const { name } = detail.toolkit;
  if (detail.auth_scheme === null)
    return "This app needs no sign-in, which GAIA can't connect yet.";
  if (detail.composio_managed)
    return "Users sign in through Composio's own app. Nothing to fill in.";
  if (detail.fields.length === 0)
    return `Each user enters their own ${name} credentials when they connect.`;
  return `Composio has no shared app for ${name}. Create one with ${name} and paste its details below.`;
}

function ToolkitHeader({
  toolkit,
}: Readonly<{ toolkit: ComposioCatalogEntry }>) {
  return (
    <div className="flex items-center gap-3">
      <IntegrationIcon
        integrationId={toolkit.slug}
        iconUrl={toolkit.logo}
        size={40}
      />
      <div className="min-w-0">
        <h3 className="truncate text-base font-medium text-ink">
          {toolkit.name}
        </h3>
        <p className="text-xs text-ink-faint">
          {toolkit.tools_count} tools
          {toolkit.categories.length > 0 &&
            ` in ${toolkit.categories.join(", ")}`}
        </p>
      </div>
    </div>
  );
}

interface ToolkitActionsProps {
  slug: string;
  toolkit: ComposioCatalogEntry;
  credentials: Record<string, string>;
  canSubmit: boolean;
}

function ToolkitActions({
  slug,
  toolkit,
  credentials,
  canSubmit,
}: Readonly<ToolkitActionsProps>) {
  const { enable, disable } = useComposioToolkitActions();
  const { name } = toolkit;

  return (
    <div className="flex items-center justify-end gap-2">
      {toolkit.status === "enabled" && (
        <GaiaButton
          variant="danger-soft"
          size="sm"
          isPending={disable.isPending}
          onPress={() => disable.mutate({ slug, name })}
        >
          <Delete02Icon className="size-4" />
          Remove
        </GaiaButton>
      )}
      {toolkit.set_up ? (
        <Chip size="sm" variant="soft" color="success">
          <CheckmarkCircle02Icon className="size-3.5" />
          <Chip.Label>Ready to connect</Chip.Label>
        </Chip>
      ) : (
        <GaiaButton
          size="sm"
          variant="primary"
          isDisabled={!canSubmit}
          isPending={enable.isPending}
          onPress={() => enable.mutate({ slug, name, credentials })}
        >
          {!enable.isPending && <Link01Icon className="size-4" />}
          {toolkit.status === "built_in" ? "Set up" : "Enable"}
        </GaiaButton>
      )}
    </div>
  );
}
