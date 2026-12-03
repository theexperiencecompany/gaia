"use client";

import { Tooltip } from "@heroui/react";
import { UserSwitchIcon } from "@icons";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useLogout } from "@/features/auth/hooks/useLogout";

/** Shown for the whole of a session a WorkOS admin started as this user; signing out ends it. */
export function ImpersonationBanner() {
  const user = useCurrentUser();
  const { logout } = useLogout();
  const [isStopping, setIsStopping] = useState(false);

  const impersonator = user?.impersonator;
  if (!impersonator) return null;

  const notice = `Viewing as ${user.name || user.email} — impersonated by ${impersonator.email}`;

  const stopImpersonating = async () => {
    setIsStopping(true);
    await logout();
  };

  return (
    <div className="flex w-full items-center justify-between gap-3 bg-amber-400/10 px-4 py-2 text-sm text-amber-400">
      <div className="flex min-w-0 items-center gap-2">
        <UserSwitchIcon className="size-4 shrink-0" />
        <Tooltip>
          <Tooltip.Trigger className="min-w-0">
            <span className="block truncate">{notice}</span>
          </Tooltip.Trigger>
          <Tooltip.Content>
            {notice}. Reason: {impersonator.reason}
          </Tooltip.Content>
        </Tooltip>
      </div>
      <GaiaButton
        variant="warning-soft"
        size="sm"
        isPending={isStopping}
        onPress={stopImpersonating}
      >
        Stop impersonating
      </GaiaButton>
    </div>
  );
}
