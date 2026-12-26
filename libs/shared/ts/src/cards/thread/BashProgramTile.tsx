import { Box, Devicon } from "@card-kit";
import { ComputerTerminal01Icon } from "@icons";
import { bashProgramIcon } from "./bash-programs";
import { STEP_ICON_PX } from "./step-icon";

const DEFAULT_BRAND = "#4CAF50";
/** A fifth of the brand colour, as the last two digits of its hex. */
const TINT_ALPHA = "33";

interface BashProgramTileProps {
  program: string | null;
  iconProgram: string | null;
}

/** The tool-call tile of a bash call: its program's logo on a tinted tile, or the terminal glyph. */
export function BashProgramTile({
  program,
  iconProgram,
}: Readonly<BashProgramTileProps>) {
  const icon = bashProgramIcon(iconProgram, program);
  const brand = icon?.brand ?? DEFAULT_BRAND;
  return (
    <Box
      className="rounded-lg p-1"
      style={{ backgroundColor: `${brand}${TINT_ALPHA}` }}
    >
      {icon?.devicon ? (
        <Devicon
          icon={icon.devicon}
          isMonochrome={icon.monochrome}
          label={program ?? "command"}
        />
      ) : (
        <ComputerTerminal01Icon
          width={STEP_ICON_PX}
          height={STEP_ICON_PX}
          color={brand}
          style={{ color: brand }}
        />
      )}
    </Box>
  );
}
