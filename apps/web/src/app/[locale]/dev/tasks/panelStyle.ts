import { createContext } from "react";

/** The two open questions about the panel's look, so the gallery can show each answer. */
export interface PanelStyle {
  /** Whether a to-do's note lines up with its title or with the panel's edge. */
  note: "edge" | "title";
  /** Whether runs and notes are always in view or open in place. */
  record: "folded" | "open";
}

export const DEFAULT_PANEL_STYLE: PanelStyle = {
  note: "edge",
  record: "folded",
};

export const PanelStyleContext = createContext<PanelStyle>(DEFAULT_PANEL_STYLE);
