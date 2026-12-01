import { ArrowDataTransferHorizontalIcon } from "@icons";
import Image from "next/image";
import type { ReactNode } from "react";

/** The pixel size of each logo inside its tile. */
export const LINK_LOGO_SIZE = 40;

interface LinkLogoPairProps {
  /** What GAIA is linking to: an integration's icon, a site's favicon, or the vault mark. */
  children: ReactNode;
}

/** GAIA's logo and the other side's, side by side, heading a page opened from a chat-app link. */
export function LinkLogoPair({ children }: LinkLogoPairProps) {
  return (
    <div className="mb-6 flex items-center justify-center gap-4">
      <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-zinc-800">
        <Image
          src="/images/logos/logo.webp"
          alt="GAIA"
          width={LINK_LOGO_SIZE}
          height={LINK_LOGO_SIZE}
          priority
        />
      </div>
      <ArrowDataTransferHorizontalIcon className="h-5 w-5 text-zinc-500" />
      <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-zinc-800">
        {children}
      </div>
    </div>
  );
}
