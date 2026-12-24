"use client";

import {
  ACCOUNT_DELETION_COPY,
  lockedAccountMessage,
  restoreFacts,
} from "@shared/settings";
import Image from "next/image";
import { FormError } from "@/components/shared/FormError";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useLogout } from "@/features/auth/hooks/useLogout";
import { useRestoreAccount } from "@/features/settings/hooks/useAccountDeletion";

interface AccountLockedScreenProps {
  eraseAfter: string;
}

/** All a person sees of GAIA while their account waits to be erased: when, and the way back. */
export function AccountLockedScreen({
  eraseAfter,
}: Readonly<AccountLockedScreenProps>) {
  const { status, restoreAccount, isRestoring, error } = useRestoreAccount();
  const { logout } = useLogout();

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 bg-primary-bg px-6 py-10 text-center dark">
      <Image
        src="/images/logos/logo.webp"
        alt="GAIA"
        width={56}
        height={56}
        priority
      />
      <div className="flex max-w-md flex-col gap-3">
        <h1 className="text-2xl font-medium text-zinc-100">
          {ACCOUNT_DELETION_COPY.lockedTitle}
        </h1>
        <p className="text-sm text-pretty text-zinc-300">
          {lockedAccountMessage(eraseAfter)}
        </p>
        {status &&
          restoreFacts(status).map((fact) => (
            <p key={fact} className="text-sm text-pretty text-zinc-400">
              {fact}
            </p>
          ))}
      </div>
      {error && <FormError>{error}</FormError>}
      <div className="flex flex-col gap-2 sm:flex-row">
        <GaiaButton
          variant="primary"
          isPending={isRestoring}
          onPress={restoreAccount}
        >
          {ACCOUNT_DELETION_COPY.restore}
        </GaiaButton>
        <GaiaButton
          variant="ghost"
          isDisabled={isRestoring}
          onPress={() => void logout()}
        >
          {ACCOUNT_DELETION_COPY.signOut}
        </GaiaButton>
      </div>
    </main>
  );
}
