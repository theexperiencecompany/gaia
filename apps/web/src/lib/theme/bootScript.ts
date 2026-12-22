export const THEME_STORAGE_KEY = "gaia-theme";

/** Runs before first paint, so a light-theme reload never flashes dark; storage can throw when cookies are blocked. */
export const THEME_BOOT_SCRIPT = `try{if(localStorage.getItem("${THEME_STORAGE_KEY}")==="light"){document.documentElement.classList.replace("dark","light")}}catch{}`;
