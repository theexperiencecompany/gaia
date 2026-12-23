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

const has = (shade: string) =>
  `:is([class^="bg-${shade}"],[class*=" bg-${shade}"])`;
const CARD = has("zinc-800");
const PANEL = has("zinc-900");

function overrideSheet(
  palette: LightPalette,
  {
    wellInCard,
    outline,
    bubble,
    sidebarControl,
    solid,
  }: Partial<PalettePreset>,
): string {
  const rows = themeTokens(palette).map((t) => `${t.token}:${t.light}`);
  // html.light outranks the shipped .light block, so the draft wins without a rebuild.
  if (!wellInCard) return `html.light{${rows.join(";")}}`;
  // White cards leave nothing for a default button to be: it takes the next shade down.
  rows.push(
    "--default:var(--background-color-zinc-700)",
    "--default-soft:var(--background-color-zinc-700)",
  );
  if (bubble) rows.push(`--chat-bubble:${bubble}`);
  if (!outline) rows.push("--outline-color-zinc-800:transparent");
  const sheet = [
    `html.light{${rows.join(";")}}`,
    `html.light ${CARD}:not(.on-media *){--background-color-zinc-900:${wellInCard}}`,
    // A field or a small button inside a card or panel needs a fill of its own to be seen.
    `html.light :is(${CARD},${PANEL}):not(.on-media *){--field-background:${outline ? "var(--background-color-zinc-700)" : wellInCard}}`,
    `html.light ${PANEL}:not(.on-media *){--background-color-zinc-800:var(--background-color-zinc-700)}`,
  ];
  // A table or code block in GAIA's message: white, with the card's grey for its rows.
  if (bubble)
    sheet.push(
      `html.light .imessage-from-them{--background-color-zinc-900:${wellInCard}}`,
      `html.light .imessage-from-them ${PANEL}{--background-color-zinc-800:${palette.surfaces["zinc-800"]}}`,
    );
  if (outline)
    sheet.push(
      `html.light :is(${CARD},${PANEL}):not(.on-media,.on-media *,${CARD} *,${PANEL} *,button){background-color:var(--color-white);box-shadow:inset 0 0 0 1px ${outline}}`,
      `html.light [data-sidebar="sidebar"]{box-shadow:inset -1px 0 0 ${outline}}`,
    );
  if (sidebarControl)
    sheet.push(
      `html.light [data-sidebar="sidebar"]{--background-color-zinc-700:${sidebarControl};--default:${sidebarControl};--default-soft:${sidebarControl};--background-color-zinc-800:var(--color-white)}`,
    );
  if (solid)
    sheet.push(
      `html.light .button--primary{--button-bg:${solid};--button-bg-hover:${solid};background-color:${solid};color:var(--color-white)}`,
      `html.light .button--primary svg{color:var(--color-white)}`,
    );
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
            style={{ backgroundColor: surfaces[shade] }}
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
