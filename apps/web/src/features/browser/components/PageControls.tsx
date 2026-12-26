"use client";

import { useEffect, useRef } from "react";
import type { LiveControls } from "../types";
import {
  PAGE_CONTROL_OVERLAY,
  type PageControlProps,
  PageList,
} from "./PageList";

interface PageControlsProps {
  controls: LiveControls;
  pick: PageControlProps["pick"];
}

/**
 * The page's dropdowns and pickers as the user's own: real, unseen inputs laid over their
 * pictures, so a tap opens the phone's or laptop's own list. Raw elements, since only the
 * browser's own draw that. Never reached by Tab, which the page itself is given.
 */
export function PageControls({ controls, pick }: Readonly<PageControlsProps>) {
  return controls.controls.map((control) => {
    const shared = {
      style: {
        left: `${(control.x / controls.width) * 100}%`,
        top: `${(control.y / controls.height) * 100}%`,
        width: `${(control.width / controls.width) * 100}%`,
        height: `${(control.height / controls.height) * 100}%`,
      },
      label: control.label || "Choose",
      control,
      pick,
    };
    return control.kind === "select" ? (
      <PageList key={control.id} {...shared} />
    ) : (
      <PagePicker key={control.id} {...shared} />
    );
  });
}

function PagePicker({
  control,
  style,
  label,
  pick,
}: Readonly<PageControlProps>) {
  const ref = useRef<HTMLInputElement>(null);
  const { value } = control;
  // Not while the user is in it: a date being typed passes through values they do not mean.
  useEffect(() => {
    const input = ref.current;
    if (input && input !== document.activeElement) input.value = value;
  }, [value]);
  return (
    <input
      ref={ref}
      type={control.kind}
      aria-label={label}
      tabIndex={-1}
      className={PAGE_CONTROL_OVERLAY}
      style={style}
      defaultValue={value}
      min={control.min}
      max={control.max}
      step={control.step || undefined}
      // A laptop opens the picker only from its small icon, which is not seen here.
      onClick={(e) => e.currentTarget.showPicker()}
      onChange={(e) => pick(control.id, e.target.value)}
    />
  );
}
