"use client";

import { ComputerTerminal01Icon } from "@icons";
import { useEffect } from "react";
import { ensureDeviconStylesheet } from "@/features/chat/components/code-block/languageIcons";
import { type BashProgramTone, bashProgramIcon } from "./bashPrograms";

const TILE_ICON_SIZE_PX = 21;
const DEFAULT_TONE: BashProgramTone = "success";

// One text colour per tone: the tile's tint and the terminal glyph both read it as currentColor.
const TONE_TEXT: Record<BashProgramTone, string> = {
  accent: "text-accent",
  success: "text-success",
  warning: "text-warning",
  danger: "text-danger",
  default: "text-zinc-300",
};

/** The tool-call tile of a bash call: its program's logo on a tinted tile, or the terminal glyph. */
export function BashProgramTile({
  program,
  iconProgram,
}: Readonly<{ program: string | null; iconProgram: string | null }>) {
  useEffect(ensureDeviconStylesheet, []);
  const icon = bashProgramIcon(iconProgram, program);

  return (
    <div
      className={`relative rounded-lg p-1 ${TONE_TEXT[icon?.tone ?? DEFAULT_TONE]}`}
    >
      <div className="absolute inset-0 rounded-lg bg-current opacity-20 backdrop-blur" />
      {icon?.devicon ? (
        <i
          className={`relative flex size-[21px] items-center justify-center text-[17px] leading-none ${icon.devicon} ${icon.monochrome ? "text-zinc-100" : "colored"}`}
          role="img"
          aria-label={program ?? "command"}
        />
      ) : (
        <ComputerTerminal01Icon
          width={TILE_ICON_SIZE_PX}
          height={TILE_ICON_SIZE_PX}
          className="relative"
        />
      )}
    </div>
  );
}
