"use client";

import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIsTruncated } from "@/hooks/ui/useIsTruncated";
import { cn } from "@/lib/utils";

const isCutOff = (element: HTMLElement) =>
  element.scrollHeight > element.clientHeight;

/** A wall of text kept to its first screenful until it is asked for whole; a short one is simply there. */
export function Folded({
  text,
  children,
}: {
  /** What it holds, so it is measured again when that changes. */
  text: string;
  children: ReactNode;
}) {
  const [isWhole, setIsWhole] = useState(false);
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const isLong = useIsTruncated(box, isCutOff, text);
  return (
    <>
      <div
        ref={setBox}
        className={cn(
          !isWhole && "max-h-52 overflow-hidden",
          !isWhole && isLong && "mask-b-from-50%",
        )}
      >
        {children}
      </div>
      {!isWhole && isLong && (
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => setIsWhole(true)}
          className="mt-2 text-sm"
        >
          Read all of it
        </GaiaButton>
      )}
    </>
  );
}
