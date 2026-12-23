"use client";

import { KeyIcon } from "@icons";
import { IconTile } from "@/components/shared/IconTile";
import { LinkButton } from "@/components/shared/LinkButton";
import {
  COMPOSIO_APP_COUNT,
  COMPOSIO_SETUP_PATH,
} from "@/features/settings/api/composioSetupApi";

/** The catalog's state before this instance has a Composio key: what the key unlocks and where to add it. */
export function ComposioKeyMissing({ onNavigate }: { onNavigate: () => void }) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-2xl bg-panel px-6 py-12 text-center">
      <IconTile tone="accent">
        <KeyIcon className="size-5" />
      </IconTile>
      <div>
        <p className="text-sm font-medium text-ink">
          Add a Composio key to browse {COMPOSIO_APP_COUNT} apps
        </p>
        <p className="mt-1 text-sm text-ink-muted">
          The catalog comes from your own Composio project, so it opens once its
          key is saved.
        </p>
      </div>
      <LinkButton
        href={COMPOSIO_SETUP_PATH}
        onClick={onNavigate}
        variant="primary"
      >
        Add Composio key
      </LinkButton>
    </div>
  );
}
