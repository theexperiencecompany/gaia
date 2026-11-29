"use client";

import { ComputerTerminal01Icon } from "@icons";
import { useEffect } from "react";
import { ensureDeviconStylesheet } from "@/features/chat/components/code-block/languageIcons";
import type { BashCommandDescription } from "./bashCommand";
import { bashProgramIcon } from "./bashPrograms";

const TERMINAL_TILE = "bg-teal-500/20";
const TERMINAL_GLYPH = "text-teal-400";
const TILE_ICON_SIZE_PX = 21;

/** The tool-call tile of a bash call: its program's logo on a brand tint, or the terminal glyph. */
export function BashProgramTile({
  description,
}: Readonly<{ description: BashCommandDescription }>) {
  useEffect(ensureDeviconStylesheet, []);
  const icon = bashProgramIcon(description);

  return (
    <div className="relative rounded-lg p-1">
      <div
        className={`absolute inset-0 rounded-lg backdrop-blur ${icon?.tile ?? TERMINAL_TILE}`}
      />
      {icon?.devicon ? (
        <i
          className={`relative flex size-[21px] items-center justify-center text-[17px] leading-none ${icon.devicon} ${icon.monochrome ? "text-zinc-100" : "colored"}`}
          role="img"
          aria-label={description.program ?? "command"}
        />
      ) : (
        <ComputerTerminal01Icon
          width={TILE_ICON_SIZE_PX}
          height={TILE_ICON_SIZE_PX}
          className={`relative ${icon?.glyph ?? TERMINAL_GLYPH}`}
        />
      )}
    </div>
  );
}
