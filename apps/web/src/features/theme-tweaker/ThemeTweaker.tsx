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
import { copyWithFeedback } from "@/lib/clipboard";
import { setThemePreference, type Theme, useTheme } from "@/lib/theme/theme";
import "./theme-tweaker.css";

const HEX_PAIR =
  /--((?:text-)?color-[\w-]+):\s*light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\)/gi;

type RoleValues = Record<string, Record<Theme, string>>;

/** Every role with a light and a dark hex, read from the stylesheet the page is using. */
function shippedRoles(): RoleValues {
  const css = [...document.styleSheets]
    .flatMap((sheet) => [...sheet.cssRules])
    .map((rule) => rule.cssText)
    .join("\n");
  return Object.fromEntries(
    [...css.matchAll(HEX_PAIR)].map(([, name, light, dark]) => [
      name,
      { light, dark },
    ]),
  );
}

const declarations = (roles: RoleValues) =>
  Object.entries(roles).map(
    ([name, { light, dark }]) => `--${name}: light-dark(${light}, ${dark});`,
  );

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
        <span className="flex w-full items-center gap-3 rounded-lg px-2 py-1 text-left hover:bg-tint">
          <ColorSwatch size="sm" />
          <span className="flex-1 text-xs text-ink">{name}</span>
          <span className="font-mono text-xs text-ink-muted">{value}</span>
        </span>
      </ColorPicker.Trigger>
      <ColorPicker.Popover className="z-top space-y-3">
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

/** Dev only: edit either theme's colours against real screens, then paste the result into libs/shared/ts/src/styles/colors.css. */
export function ThemeTweaker() {
  const theme = useTheme();
  const [roles, setRoles] = useState(shippedRoles);

  return (
    <aside
      data-theme-tweaker
      aria-label="Theme tweaker"
      className="fixed right-4 bottom-4 z-top flex max-h-[70vh] w-80 flex-col rounded-2xl bg-card shadow-floating"
    >
      <style>{`html:root{${declarations(roles).join("")}}`}</style>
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
          onPress={() => copyWithFeedback(declarations(roles).join("\n"))}
        >
          Copy colours
        </GaiaButton>
      </div>
      <div className="overflow-y-auto px-3 pb-3">
        {Object.entries(roles).map(([name, values]) => (
          <ShadeRow
            key={name}
            name={name.replace(/^color-/, "")}
            value={values[theme]}
            onChange={(hex) =>
              setRoles((current) => ({
                ...current,
                [name]: { ...current[name], [theme]: hex },
              }))
            }
          />
        ))}
      </div>
    </aside>
  );
}
