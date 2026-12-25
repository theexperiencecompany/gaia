const LOGO = /^\/images\/icons\/([\w-]+)\.\w+$/;

/**
 * Where in `libs/shared/assets/mascot` one of our app logos is drawn for GAIA to hold up;
 * null for a logo that lives elsewhere, which is held as it is.
 */
export function heldLogoPath(logo: string): string | null {
  const [, name] = LOGO.exec(logo) ?? [];
  return name ? `apps/${name}.webp` : null;
}
