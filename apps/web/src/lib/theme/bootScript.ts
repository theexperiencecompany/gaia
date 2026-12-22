export const THEME_STORAGE_KEY = "gaia-theme";

export const PREFERS_LIGHT = "(prefers-color-scheme: light)";

/**
 * Picks the theme before first paint, so a light page never flashes dark: the saved choice,
 * or the device's own setting. The markup ships dark; reading storage throws when cookies are blocked.
 */
export const THEME_BOOT_SCRIPT = `{let t=null;try{t=localStorage.getItem("${THEME_STORAGE_KEY}")}catch{}if(t==="light"||(t!=="dark"&&matchMedia("${PREFERS_LIGHT}").matches))document.documentElement.classList.replace("dark","light")}`;
