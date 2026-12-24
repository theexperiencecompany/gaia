"use client";

import { Chip, Tooltip } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { LinkButton } from "@/components/shared/LinkButton";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { COMPOSIO_SETUP_PATH } from "@/features/settings/api/composioSetupApi";

const ASK_ADMIN = "Ask this instance's admin to set it up.";

/** Stands in for Connect on an integration this instance has no Composio auth config for; the admin gets the fix. */
export function InstanceSetupNotice() {
  const role = useCurrentUser()?.role;
  if (role === "admin") {
    return (
      <Tooltip>
        <LinkButton
          variant="warning-soft"
          href={COMPOSIO_SETUP_PATH}
          size="sm"
          className="shrink-0 text-xs"
        >
          Set up
        </LinkButton>

        <Tooltip.Content>Not set up on this instance yet</Tooltip.Content>
      </Tooltip>
    );
  }
  return (
    <Tooltip>
      <Tooltip.Trigger>
        <Chip size="sm" variant="secondary">
          Not set up here
        </Chip>
      </Tooltip.Trigger>
      <Tooltip.Content>{ASK_ADMIN}</Tooltip.Content>
    </Tooltip>
  );
}

/** The integration panel's version: why Connect is missing, and the fix, in place of a toast. */
export function InstanceSetupCallout({ name }: Readonly<{ name: string }>) {
  const role = useCurrentUser()?.role;
  return (
    <div className={surfaceVariants({ className: "flex flex-col gap-3" })}>
      <div>
        <p className="text-sm font-medium text-ink">
          {name} isn&apos;t set up on this instance
        </p>
        <p className="mt-1 text-xs text-ink-muted">
          {role === "admin"
            ? "Enable it in Integrations setup, then anyone here can connect it."
            : ASK_ADMIN}
        </p>
      </div>
      {role === "admin" && (
        <LinkButton
          href={COMPOSIO_SETUP_PATH}
          size="sm"
          variant="primary"
          className="self-start"
        >
          Set it up
        </LinkButton>
      )}
    </div>
  );
}
