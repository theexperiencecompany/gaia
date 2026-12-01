"use client";

import { LockPasswordIcon } from "@icons";
import Image from "next/image";
import { useState } from "react";

import { faviconUrl } from "@/lib/favicon";

interface VaultMarkProps {
  /** The host a login or key is used on: its favicon stands for it. */
  site: string | null;
  /** An integration's own icon, for a connector key or an MCP token. */
  iconUrl: string | null;
  size: number;
}

/** What a secret is for, as one mark: the integration's icon, the site's favicon, or the vault lock. */
export function VaultMark({ site, iconUrl, size }: VaultMarkProps) {
  const [failed, setFailed] = useState(false);
  const src = iconUrl ?? (site ? faviconUrl(site, size * 2) : null);
  if (!src || failed) {
    return (
      <LockPasswordIcon
        className="text-zinc-300"
        style={{ width: size * 0.7, height: size * 0.7 }}
      />
    );
  }
  return (
    <Image
      src={src}
      alt=""
      width={size}
      height={size}
      className="rounded-lg object-contain"
      unoptimized
      onError={() => setFailed(true)}
    />
  );
}
