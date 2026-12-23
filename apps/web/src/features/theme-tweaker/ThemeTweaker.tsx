"use client";

import {
  ColorArea,
  ColorField,
  ColorPicker,
  ColorSlider,
  ColorSwatch,
} from "@heroui/react";
import { useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  LIGHT_PALETTE,
  type LightPalette,
  themeTokens,
} from "@/config/theme/palette";
import {
  PALETTE_PRESETS,
  type PalettePreset,
} from "@/features/theme-tweaker/presets";
import { copyWithFeedback } from "@/lib/clipboard";
import { setThemePreference, useTheme } from "@/lib/theme/theme";
import "./theme-tweaker.css";

type Group = keyof LightPalette;

const GROUPS: { key: Group; label: string }[] = [
  { key: "surfaces", label: "Surfaces" },
  { key: "ink", label: "Text and icons" },
  { key: "lines", label: "Borders and dividers" },
];

const CARD = ':is([class^="bg-zinc-800"],[class*=" bg-zinc-800"])';

function overrideSheet(
  palette: LightPalette,
  { wellInCard, darkSidebar }: Partial<PalettePreset>,
): string {
  const tokens = themeTokens(palette);
  const rows = tokens.map((t) => `${t.token}:${t.light}`);
  // html.light outranks the shipped .light block, so the draft wins without a rebuild.
  if (!wellInCard) return `html.light{${rows.join(";")}}`;
  // White cards leave nothing for a default button to be: it takes the next shade down.
  rows.push(
    "--default:var(--background-color-zinc-700)",
    "--default-soft:color-mix(in oklab,var(--background-color-zinc-700) 85%,transparent)",
  );
  const sheet = [
    `html.light{${rows.join(";")}}`,
    `html.light ${CARD}:not(.on-media *){--background-color-zinc-900:${wellInCard}}`,
  ];
  if (darkSidebar) {
    const dark = tokens.map((t) => `${t.token}:var(--color-${t.color})`);
    dark.push(
      `--background-color-secondary-bg:${darkSidebar}`,
      "--background-color-zinc-800:rgb(255 255 255/.12)",
      "--default:rgb(255 255 255/.14)",
      "--default-soft:rgb(255 255 255/.12)",
      "--default-foreground:#fff",
      "--default-soft-foreground:#fff",
      "--accent-soft-foreground:#00bbff",
      "--foreground:#fff",
      "--muted:#c9d3df",
      "--text-color-zinc-400:#c9d3df",
      "--text-color-zinc-500:#a9b6c6",
      "--text-color-zinc-600:#a9b6c6",
      "--text-color-zinc-700:#8c9bb0",
      "--show-on-dark:block;--show-on-light:none;--flip-on-dark:invert(1);--flip-on-light:none;color:#fff",
    );
    sheet.push(`html.light [data-sidebar="sidebar"]{${dark.join(";")}}`);
  }
  return sheet.join("");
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

const PRESET_KEY = "gaia-dev-palette";

function PresetRow({
  preset,
  isPicked,
  onPick,
}: Readonly<{
  preset: PalettePreset;
  isPicked: boolean;
  onPick: () => void;
}>) {
  const { surfaces } = preset.palette;
  return (
    <GaiaButton
      variant={isPicked ? "primary" : "ghost"}
      className="h-auto w-full justify-start gap-3 px-2 py-2 text-left"
      onPress={onPick}
    >
      <span className="flex shrink-0 overflow-hidden rounded-lg outline-1 outline-(--image-edge)">
        {["secondary-bg", "primary-bg", "zinc-800", "zinc-700"].map((shade) => (
          <span
            key={shade}
            className="h-8 w-4"
            style={{
              backgroundColor:
                (shade === "secondary-bg" && preset.darkSidebar) ||
                surfaces[shade],
            }}
          />
        ))}
      </span>
      <span className="min-w-0 flex-1 whitespace-normal">
        <span className="block text-sm font-medium">{preset.name}</span>
        <span className="block text-xs opacity-70">{preset.note}</span>
      </span>
    </GaiaButton>
  );
}

/**
 * Dev only, on every page: flip between light palettes on the real screen, or edit one shade,
 * then paste the result into config/theme/palette.ts. The pick follows you from page to page.
 */
export function ThemeTweaker() {
  const theme = useTheme();
  const [palette, setPalette] = useState(LIGHT_PALETTE);
  const [presetId, setPresetId] = useState("current");
  const [isOpen, setIsOpen] = useState(true);
  const [isEditing, setIsEditing] = useState(false);

  const preset =
    PALETTE_PRESETS.find((p) => p.id === presetId) ?? PALETTE_PRESETS[0];

  const pick = (id: string | null) => {
    const next = PALETTE_PRESETS.find((p) => p.id === id) ?? PALETTE_PRESETS[0];
    setPresetId(next.id);
    setPalette(next.palette);
    localStorage.setItem(PRESET_KEY, next.id);
  };

  useEffect(() => pick(localStorage.getItem(PRESET_KEY)), []);

  const setShade = (group: Group, name: string, hex: string) =>
    setPalette((current) => ({
      ...current,
      [group]: { ...current[group], [name]: hex },
    }));

  if (!isOpen)
    return (
      <div className="fixed bottom-4 left-1/2 z-1000 -translate-x-1/2">
        <style>{overrideSheet(palette, preset)}</style>
        <GaiaButton size="sm" onPress={() => setIsOpen(true)}>
          Palettes
        </GaiaButton>
      </div>
    );

  return (
    <aside
      data-theme-tweaker
      aria-label="Theme tweaker"
      className="fixed right-4 bottom-4 z-1000 flex max-h-[70vh] w-80 flex-col rounded-2xl bg-zinc-800 shadow-xl"
    >
      <style>{overrideSheet(palette, preset)}</style>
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
          onPress={() => setIsOpen(false)}
        >
          Hide
        </GaiaButton>
        <GaiaButton
          size="sm"
          variant="default-solid"
          onPress={() => copyWithFeedback(JSON.stringify(palette, null, 2))}
        >
          Copy
        </GaiaButton>
      </div>
      <div className="space-y-4 overflow-y-auto px-3 pb-3">
        <div className="space-y-1">
          {PALETTE_PRESETS.map((option) => (
            <PresetRow
              key={option.id}
              preset={option}
              isPicked={option.id === presetId}
              onPick={() => pick(option.id)}
            />
          ))}
        </div>
        <GaiaButton
          size="sm"
          variant="default-soft"
          fullWidth
          onPress={() => setIsEditing((on) => !on)}
        >
          {isEditing ? "Hide shades" : "Edit shades"}
        </GaiaButton>
        {(isEditing ? GROUPS : []).map(({ key, label }) => (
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
