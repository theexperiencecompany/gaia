// Main font configuration file
import { gaiaSoft } from "./gaia-soft";
import { geistMono } from "./geist-mono";
import { inter } from "./inter";

// Export fonts
export { gaiaSoft, geistMono, inter };

// Set Inter as the default font
export const defaultFont = inter;

// Helper function to get font variables
export function getAllFontVariables() {
  return `${inter.variable} ${geistMono.variable} ${gaiaSoft.variable}`;
}
