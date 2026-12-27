"use client";

import { type ReactNode, useContext } from "react";

import { Avatar, AvatarImage } from "@/components/ui/avatar";
import { AskFacesContext } from "@/features/tasks/hooks/useAskFaces";

/** Somebody by their photo, with the app they wrote in at its corner; until there is one, what stands in for it. */
export function Face({
  address,
  size,
  badge,
  fallback = null,
}: {
  address?: string | null;
  size: number;
  badge?: ReactNode;
  fallback?: ReactNode;
}) {
  const faces = useContext(AskFacesContext);
  const src = address ? faces[address] : undefined;
  if (!src) return fallback;
  return (
    <span className="relative flex shrink-0">
      <Avatar className="bg-tint" style={{ width: size, height: size }}>
        <AvatarImage src={src} alt="" className="object-cover" />
      </Avatar>
      {badge && <span className="absolute -right-1 -bottom-1">{badge}</span>}
    </span>
  );
}
