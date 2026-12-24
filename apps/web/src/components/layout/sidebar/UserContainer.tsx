import { Skeleton } from "@heroui/react";
import Image from "next/image";
import React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronsDownUp, ChevronsUpDown } from "@/components/shared/icons";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { paywallCopyFor } from "@/features/pricing/constants";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import SettingsMenu from "@/features/settings/components/SettingsMenu";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { Avatar, AvatarFallback, AvatarImage } from "../../ui/avatar";

export default function UserContainer() {
  const user = useCurrentUser();
  const { isPaid, isUnknown, hasEverSubscribed, paymentFailed } = useIsPaid();
  // Self-host instances have no billing — the plan chip makes no sense there.
  const billingHidden = !useDeployment().bills;
  const [isOpen, setIsOpen] = React.useState(false);

  return (
    <SettingsMenu onOpenChange={setIsOpen}>
      <GaiaButton
        variant="ghost"
        className="group/triggerbtn pointer-events-auto relative flex w-full flex-row h-12 justify-between gap-3"
        inset="tight"
      >
        <div className="flex items-center gap-3">
          <Avatar className="size-7 bg-void">
            <AvatarImage src={user?.picture ?? undefined} alt="User Avatar" />
            <AvatarFallback>
              <Image
                src={"/images/avatars/default.webp"}
                width={30}
                height={30}
                alt="Default profile picture"
              />
            </AvatarFallback>
          </Avatar>
          <div className="flex flex-col items-start -space-y-0.5">
            <span className="text-sm">{user?.name || user?.email}</span>
            {!billingHidden &&
              (isUnknown ? (
                <Skeleton className="h-2.5 w-12 rounded-full" />
              ) : (
                <span className="text-2xs text-ink-muted">
                  {isPaid
                    ? "GAIA Pro"
                    : paywallCopyFor({ hasEverSubscribed, paymentFailed })
                        .planLabel}
                </span>
              ))}
          </div>
        </div>
        {isOpen ? (
          <ChevronsDownUp
            className="text-ink-faint transition"
            width={20}
            height={20}
          />
        ) : (
          <ChevronsUpDown
            className="text-ink-faint transition"
            width={20}
            height={20}
          />
        )}
      </GaiaButton>
    </SettingsMenu>
  );
}
