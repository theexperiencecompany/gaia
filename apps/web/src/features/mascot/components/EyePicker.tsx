import { eyeThumb } from "@shared/mascot/composeLook";
import {
  EYE_COLOURS,
  EYE_STYLES,
  type EyeColour,
} from "@shared/mascot/options";
import Image from "next/image";
import type { CSSProperties } from "react";
import { Press } from "@/components/card-kit/press";
import { NameTip } from "@/features/mascot/components/NameTip";
import { artUrl } from "@/features/mascot/config/art";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { cn } from "@/lib/utils";

/** The swatch that leaves the colour to the skin: a turn through the others. */
const ANY_COLOUR = `conic-gradient(${[...EYE_COLOURS.slice(1), EYE_COLOURS[1]]
  .map(({ glow }) => glow)
  .join(", ")})`;

const SWATCHES: readonly {
  id: EyeColour | null;
  label: string;
  fill?: string;
}[] = [
  { id: null, label: "Match the skin" },
  ...EYE_COLOURS.map(({ id, label, glow }) => ({ id, label, fill: glow })),
];

/** How GAIA's eyes are drawn, and what they glow: the colour of its skin, or one of their own. */
export function EyePicker({ edit }: Readonly<{ edit: MascotDraft }>) {
  const { eye_style, eye_colour } = edit.draft;
  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-2">
        {EYE_STYLES.map(({ id, label }) => (
          <Press
            key={id}
            aria-pressed={id === eye_style}
            onPress={() => edit.setEyeStyle(id)}
            className={cn(
              "flex flex-col items-center gap-1.5 rounded-2xl p-1.5 pb-2 text-xs transition-[background-color,scale] duration-150 active:scale-95",
              id === eye_style
                ? "bg-accent-soft text-ink inset-ring-2 inset-ring-accent"
                : "bg-inset text-ink-muted hover:bg-control",
            )}
          >
            <Image
              src={artUrl(eyeThumb(id))}
              alt=""
              width={420}
              height={420}
              unoptimized
              draggable={false}
              className="h-16 w-full rounded-xl object-cover"
            />
            {label}
          </Press>
        ))}
      </div>
      <fieldset className="flex justify-between p-1">
        <legend className="sr-only">Eye colour</legend>
        {SWATCHES.map(({ id, label, fill }) => {
          const isSelected = id === (eye_colour ?? null);
          return (
            <NameTip key={label} name={label}>
              <Press
                aria-label={label}
                aria-pressed={isSelected}
                onPress={() => edit.setEyeColour(id)}
                style={
                  (id
                    ? { "--picked": fill }
                    : { "--any-colour": ANY_COLOUR }) as CSSProperties
                }
                className={cn(
                  "size-7 rounded-full transition-[scale] duration-150 active:scale-90",
                  id ? "bg-picked" : "bg-(image:--any-colour)",
                  isSelected &&
                    "outline-2 outline-accent outline-solid outline-offset-2",
                )}
              />
            </NameTip>
          );
        })}
      </fieldset>
    </div>
  );
}
