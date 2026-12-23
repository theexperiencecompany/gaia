"use client";

import {
  ColorArea,
  ColorField,
  ColorPicker,
  ColorSlider,
  ColorSwatch,
} from "@heroui/react";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  LIGHT_PALETTE,
  type LightPalette,
  themeTokens,
} from "@/config/theme/palette";
import { copyWithFeedback } from "@/lib/clipboard";
import { setThemePreference, useTheme } from "@/lib/theme/theme";
import "./theme-tweaker.css";

type Group = keyof LightPalette;

const GROUPS: { key: Group; label: string }[] = [
  { key: "surfaces", label: "Surfaces" },
  { key: "ink", label: "Text and icons" },
  { key: "lines", label: "Borders and dividers" },
];

function overrideSheet(palette: LightPalette): string {
  const rows = themeTokens(palette).map((t) => `${t.token}:${t.light}`);
  // html.light outranks the shipped .light block, so the draft wins without a rebuild.
  return `html.light{${rows.join(";")}}`;
}

function ShadeRow({
  name,
  value,
  onChange,
}: Readonly<{
  name: string;
  value: string;
  onChange: (hex: string) => void;
}>) {
  return (
    <ColorPicker
      value={value}
      onChange={(color) => onChange(color.toString("hex").toLowerCase())}
    >
      <ColorPicker.Trigger className="w-full">
        <span className="flex w-full items-center gap-3 rounded-lg px-2 py-1 text-left hover:bg-white/5">
          <ColorSwatch size="sm" />
          <span className="flex-1 text-xs text-zinc-200">{name}</span>
          <span className="font-mono text-xs text-zinc-400">{value}</span>
        </span>
      </ColorPicker.Trigger>
      <ColorPicker.Popover className="z-1001 space-y-3">
        <ColorArea
          colorSpace="hsb"
          xChannel="saturation"
          yChannel="brightness"
          aria-label={`${name} shade`}
        >
          <ColorArea.Thumb />
        </ColorArea>
        <ColorSlider channel="hue" colorSpace="hsb" aria-label={`${name} hue`}>
          <ColorSlider.Track>
            <ColorSlider.Thumb />
          </ColorSlider.Track>
        </ColorSlider>
        <ColorField aria-label={`${name} hex`}>
          <ColorField.Group>
            <ColorField.Input />
          </ColorField.Group>
        </ColorField>
      </ColorPicker.Popover>
    </ColorPicker>
  );
}

/** Dev only: edit the light palette against real screens, then paste the result into config/theme/palette.ts. */
export function ThemeTweaker() {
  const theme = useTheme();
  const [palette, setPalette] = useState(LIGHT_PALETTE);

  const setShade = (group: Group, name: string, hex: string) =>
    setPalette((current) => ({
      ...current,
      [group]: { ...current[group], [name]: hex },
    }));

  return (
    <aside
      data-theme-tweaker
      aria-label="Theme tweaker"
      className="fixed right-4 bottom-4 z-1000 flex max-h-[70vh] w-80 flex-col rounded-2xl bg-zinc-800 shadow-xl"
    >
      <style>{overrideSheet(palette)}</style>
      <div className="flex items-center gap-2 p-3">
        <GaiaButton
          size="sm"
          onPress={() =>
            setThemePreference(theme === "light" ? "dark" : "light")
          }
        >
          {theme === "light" ? "Show dark" : "Show light"}
        </GaiaButton>
        <GaiaButton
          size="sm"
          variant="default-solid"
          onPress={() => setPalette(LIGHT_PALETTE)}
        >
          Reset
        </GaiaButton>
        <GaiaButton
          size="sm"
          variant="default-solid"
          onPress={() => copyWithFeedback(JSON.stringify(palette, null, 2))}
        >
          Copy palette
        </GaiaButton>
      </div>
      <div className="space-y-4 overflow-y-auto px-3 pb-3">
        {GROUPS.map(({ key, label }) => (
          <section key={key}>
            <h2 className="mb-1 px-2 text-xs font-medium text-zinc-400">
              {label}
            </h2>
            {Object.entries(palette[key]).map(([name, value]) => (
              <ShadeRow
                key={name}
                name={name}
                value={value}
                onChange={(hex) => setShade(key, name, hex)}
              />
            ))}
          </section>
        ))}
      </div>
    </aside>
  );
}
