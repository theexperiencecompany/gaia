import Image from "next/image";
import { NameTip } from "@/features/mascot/components/NameTip";
import {
  EYE_COLOURS,
  EYE_STYLES,
  type EyeColour,
} from "@/features/mascot/config/mascot";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { eyeThumb } from "@/features/mascot/utils/composeLook";
import { cn } from "@/lib/utils";

/** The swatch that leaves the colour to the skin. */
const ANY_COLOUR =
  "conic-gradient(#ff5a4a, #ffae1f, #1fe08a, #14b8ff, #9a5bff, #ff4fd8, #ff5a4a)";

/** How GAIA's eyes are drawn, and what they glow: the colour of its skin, or one of their own. */
export function EyePicker({ edit }: Readonly<{ edit: MascotDraft }>) {
  const { eye_style, eye_colour } = edit.draft;
  const colours: {
    id: EyeColour | null;
    label: string;
    glow: string;
  }[] = [
    {
      id: null,
      label: "Match the skin",
      glow: ANY_COLOUR,
    },
    ...EYE_COLOURS,
  ];
  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-2">
        {EYE_STYLES.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            aria-pressed={id === eye_style}
            onClick={() => edit.setEyeStyle(id)}
            className={cn(
              "flex cursor-pointer flex-col items-center gap-1.5 rounded-2xl p-1.5 pb-2 text-xs outline-accent transition-[background-color,scale] duration-150 active:scale-95",
              id === eye_style
                ? "bg-accent/20 text-zinc-100 ring-2 ring-accent ring-inset"
                : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700",
            )}
          >
            <Image
              src={eyeThumb(id)}
              alt=""
              width={420}
              height={420}
              unoptimized
              draggable={false}
              className="h-16 w-full rounded-xl object-cover"
            />
            {label}
          </button>
        ))}
      </div>
      <fieldset className="flex justify-between p-1">
        <legend className="sr-only">Eye colour</legend>
        {colours.map(({ id, label, glow }) => (
          <NameTip key={label} name={label}>
            <button
              type="button"
              aria-label={label}
              aria-pressed={id === (eye_colour ?? null)}
              onClick={() => edit.setEyeColour(id)}
              style={{ background: glow }}
              className={cn(
                "size-7 cursor-pointer rounded-full outline-accent transition-[scale] duration-150 active:scale-90",
                id === (eye_colour ?? null) &&
                  "ring-2 ring-accent ring-offset-2 ring-offset-zinc-900",
              )}
            />
          </NameTip>
        ))}
      </fieldset>
    </div>
  );
}
