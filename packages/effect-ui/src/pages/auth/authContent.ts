/**
 * Copy, class strings and image paths shared by the public auth pages, taken
 * from the React components each page renders:
 * `apps/web/src/features/auth/components/{AuthShell,LoginForm,SignupForm,RegistrationClosedNotice}.tsx`,
 * `apps/web/src/components/shared/{FormError,SecretInput,RedirectLoader}.tsx`,
 * `apps/web/src/features/landing/components/hero/HeroImage.tsx` and
 * `apps/web/src/app/[locale]/(landing)/desktop-login/{desktop-login-client,self-host-server-form}.tsx`.
 *
 * Every class string is the one `@heroui/theme` resolves for the same props,
 * merged with the call site's `className` the way `cn` merges it (tailwind-merge
 * drops the earlier of two conflicting utilities, so `text-small` on a
 * primary-coloured Link never reaches the DOM).
 */

import type { TimeOfDay } from "./timeOfDay";

// ---------------------------------------------------------------------------
// Copy
// ---------------------------------------------------------------------------

export const LOGIN_COPY = {
  title: "Welcome back",
  subtitle: "Sign in to your self-hosted GAIA instance.",
  emailLabel: "Email",
  emailPlaceholder: "you@example.com",
  passwordLabel: "Password",
  forgot: "Forgot password?",
  submit: "Sign in",
  signup: "Need an account? Sign up",
  invalidCredentials: "Invalid email or password.",
  genericError: "Could not sign you in right now. Please try again.",
  resetTitle: "Reset admin password",
  resetBody:
    "If you are the admin and forgot your password, run this on the host that runs GAIA:",
  resetCommand:
    "docker compose -p gaia-selfhost exec gaia-backend python -m app.scripts.reset_admin_password",
  resetFootnote:
    "It prints a new password for the admin account and signs out every admin session. Sign in with it, then change it in Settings. Your account and data stay as they are.",
} as const;

export const SIGNUP_COPY = {
  title: "Create your account",
  closedTitle: "Sign-ups are closed",
  firstAccountSubtitle:
    "Set up the administrator account for this GAIA instance.",
  memberSubtitle: "Join this GAIA instance.",
  closedSubtitle: "This GAIA instance is invite only.",
  nameLabel: "Name",
  namePlaceholder: "Optional",
  emailLabel: "Email",
  emailPlaceholder: "you@example.com",
  passwordLabel: "Password",
  passwordDescription: "At least 8 characters",
  submit: "Create account",
  inviteInvalid:
    "This invite link was already used or has expired. Ask for a new one.",
  genericError: "Could not create your account. Please try again.",
  closedNotice:
    "Sign-ups here need an invite link. Ask the person who runs this GAIA.",
  signInInstead: "Sign in instead",
} as const;

export const DESKTOP_COPY = {
  heading: "Welcome to GAIA Desktop",
  subtitle: "Sign in to your account to continue",
  openLogin: "Open Login in Browser",
  useOwnServer: "Use my own server",
  serverAddressLabel: "Server address",
  serverAddressPlaceholder: "https://gaia.example.com",
  serverAddressDescription: "The address you open GAIA at in your browser.",
  connect: "Connect",
  footer: "By signing in, you agree to our Terms of Service and Privacy Policy",
} as const;

export const REDIRECT_COPY = {
  label: "Redirecting you...",
} as const;

export const MIN_PASSWORD_LENGTH = 8;

/** The shortest-password message `SignupForm` builds from the constant. */
export const PASSWORD_TOO_SHORT = `Password must be at least ${MIN_PASSWORD_LENGTH} characters.`;

// ---------------------------------------------------------------------------
// Images
// ---------------------------------------------------------------------------

/** `HeroImage`'s time-of-day wallpapers, webp first and png over it. */
export const WALLPAPERS: Readonly<
  Record<TimeOfDay, { readonly webp: string; readonly png: string }>
> = {
  morning: {
    webp: "/images/wallpapers/swiss_morning.webp",
    png: "/images/wallpapers/swiss_morning.png",
  },
  day: {
    webp: "/images/wallpapers/swiss.webp",
    png: "/images/wallpapers/swiss.png",
  },
  evening: {
    webp: "/images/wallpapers/swiss_evening.webp",
    png: "/images/wallpapers/swiss_evening.png",
  },
  night: {
    webp: "/images/wallpapers/swiss_night.webp",
    png: "/images/wallpapers/swiss_night.png",
  },
};

export const AUTH_IMAGES = {
  wordmark: "/images/logos/text_w_logo_white.webp",
  logo: "/images/logos/logo.webp",
  desktopDock: "/images/screenshots/desktop_dock.png",
} as const;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

export const HERO_WRAPPER = "relative h-full w-full overflow-hidden";
export const HERO_TRACK = "absolute inset-0 h-full w-full";
export const HERO_TOP_FADE =
  "pointer-events-none absolute inset-x-0 -top-20 z-10 h-[30vh] bg-linear-to-b from-background to-transparent opacity-50";
export const HERO_BOTTOM_FADE =
  "pointer-events-none absolute inset-x-0 bottom-0 z-10 h-[20vh] bg-linear-to-t from-background to-transparent";
export const HERO_FRAME = "absolute inset-0 h-full w-full";
export const HERO_IMAGE_BOX = "relative h-full w-full";
export const HERO_IMAGE = "object-cover transition duration-200 opacity-100";
export const HERO_OVERLAY = "object-cover transition-opacity opacity-100";

export const AUTH_PAGE =
  "relative flex min-h-screen w-full items-center justify-center";
export const AUTH_BACKDROP = "fixed inset-0 z-0 opacity-60";
export const AUTH_COLUMN = "relative z-10 w-full max-w-md px-6";
export const AUTH_CARD =
  "flex flex-col rounded-3xl bg-zinc-100/10 p-8 backdrop-blur-lg";
export const AUTH_LOGO_ROW = "mb-6 flex justify-center";
export const AUTH_TITLE = "mb-1 text-center text-2xl font-semibold text-white";
export const AUTH_SUBTITLE =
  "mb-8 text-center text-sm font-light text-zinc-300";

export const FORM_STACK = "flex flex-col gap-4";
export const FORGOT_ROW = "flex justify-end";

export const ERROR_ROW =
  "flex items-center gap-2 rounded-xl bg-red-400/10 px-3 py-2 text-sm text-red-400";
export const CLOSED_STACK = "flex flex-col items-center gap-4";
export const CLOSED_NOTICE =
  "flex items-center gap-2 rounded-xl bg-amber-400/10 px-3 py-2 text-sm text-amber-400";

// HeroUI appends these three utilities to a label only when the field is
// required, in this order and position, so a non-required label is the same
// string without them.
export const REQUIRED_MARK =
  "after:content-['*'] after:text-danger after:ms-0.5";

// `input({ variant: "faded", labelPlacement: "inside" })`, the LoginForm and
// SignupForm fields' variant.
export const INPUT_FADED_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full";
export const INPUT_FADED_LABEL =
  "absolute z-10 pointer-events-none origin-top-left shrink-0 rtl:origin-top-right subpixel-antialiased block text-foreground-500 cursor-text after:content-['*'] after:text-danger after:ms-0.5 will-change-auto !duration-200 !ease-out motion-reduce:transition-none transition-[transform,color,left,opacity,translate,scale] group-data-[filled-within=true]:text-default-600 group-data-[filled-within=true]:pointer-events-auto group-data-[filled-within=true]:scale-85 text-small group-data-[filled-within=true]:-translate-y-[calc(50%_+_var(--heroui-font-size-small)/2_-_6px_-_var(--heroui-border-width-medium))] pe-2 max-w-full text-ellipsis overflow-hidden";
export const INPUT_FADED_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent shadow-xs px-3 bg-default-100 border-medium border-default-200 data-[hover=true]:border-default-400 focus-within:border-default-400 min-h-10 rounded-medium flex-col items-start justify-center gap-0 !duration-150 transition-colors motion-reduce:transition-none outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background h-14 py-2";
export const INPUT_FADED_INNER =
  "inline-flex w-full items-center h-full box-border group-data-[has-label=true]:items-end";
export const INPUT_FADED_CONTROL =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small";

// `input({ variant: "flat", labelPlacement: "inside" })`, the desktop
// server-address field.
export const INPUT_FLAT_BASE = INPUT_FADED_BASE;
export const INPUT_FLAT_LABEL =
  "absolute z-10 pointer-events-none origin-top-left shrink-0 rtl:origin-top-right subpixel-antialiased block text-foreground-500 cursor-text after:content-['*'] after:text-danger after:ms-0.5 will-change-auto !duration-200 !ease-out motion-reduce:transition-none transition-[transform,color,left,opacity,translate,scale] group-data-[filled-within=true]:text-default-600 group-data-[filled-within=true]:pointer-events-auto group-data-[filled-within=true]:scale-85 text-small group-data-[filled-within=true]:-translate-y-[calc(50%_+_var(--heroui-font-size-small)/2_-_6px)] pe-2 max-w-full text-ellipsis overflow-hidden";
export const INPUT_FLAT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent shadow-xs px-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 min-h-10 rounded-medium flex-col items-start justify-center gap-0 transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background h-14 py-2";
export const INPUT_FLAT_INNER =
  "inline-flex w-full items-center h-full box-border group-data-[has-label=true]:items-end pb-0.5";
export const INPUT_FLAT_CONTROL =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";

export const HELPER_WRAPPER =
  "hidden group-data-[has-helper=true]:flex p-1 relative flex-col gap-1.5";
export const HELPER_DESCRIPTION = "text-tiny text-foreground-400";

// `button({ variant: "light", size: "sm", radius: "full" })` + the call site's
// className.
/** `button({ variant: "light", size: "sm", radius: "full" })` + `text-xs text-zinc-400`. */
export const FORGOT_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 text-xs text-zinc-400";
export const USE_OWN_SERVER_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 text-zinc-400";

/** `button({ variant: "light", size: "sm", radius: "full", isIconOnly: true })`. */
export const SECRET_TOGGLE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 min-w-8 w-8 h-8 text-zinc-500";

/** `button({ color: "primary" })` + `className="w-full"`. */
export const PRIMARY_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover w-full";

/** HeroUI's `isDisabled`/`isLoading` variant utilities on a Button or Input. */
export const BUTTON_DISABLED = "opacity-disabled pointer-events-none";

/** `link({ size: "sm", color: "primary" })`, merged with the call site's class. */
export const PRIMARY_LINK =
  "relative inline-flex items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small text-primary no-underline hover:opacity-hover active:opacity-disabled transition-opacity";
export const SIGNUP_LINK = `${PRIMARY_LINK} self-center`;

/** `RaisedButton`'s cva base + size, merged with the call site's className. */
export const RAISED_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-11 rounded-lg px-8 before:rounded-lg w-full font-medium hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";
export const RAISED_DESKTOP_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased h-10 px-4 py-2 rounded-xl before:rounded-xl w-fit gap-3 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

/**
 * The inline style `RaisedButton` builds for `color="#00bbff"`: the colour, the
 * black text `getContrastColor` picks for its luminance, the translucent
 * border, the shadow and the three custom properties the `hover:` and
 * `before:` utilities read.
 */
export const RAISED_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

// ---------------------------------------------------------------------------
// Desktop login classes
// ---------------------------------------------------------------------------

export const DESKTOP_PAGE =
  "flex min-h-screen w-full items-center justify-center bg-black";
export const DESKTOP_COLUMN = "relative z-10 w-full max-w-xl px-6";
export const DESKTOP_CARD =
  "rounded-4xl bg-zinc-100/10 p-8 backdrop-blur-lg flex items-center flex-col";
export const DESKTOP_IMAGE_ROW = "mb-8 flex justify-center";
export const DESKTOP_IMAGE = "rounded-2xl";
export const DESKTOP_TITLE =
  "mb-2 text-center text-4xl font-semibold text-white";
export const DESKTOP_SUBTITLE =
  "mb-8 text-center text-zinc-300 text-xl font-light";
export const DESKTOP_TOGGLE_ROW = "mt-6 flex w-full justify-center";
export const DESKTOP_FOOTER =
  "mt-6 text-center text-xs text-zinc-500 font-light";
export const DESKTOP_SPINNER_ROW = "flex justify-center py-4";
export const SERVER_FORM_STACK = "flex w-full flex-col gap-4";
export const SERVER_FORM = "flex flex-col gap-3";
export const SPINNER_BASE =
  "relative inline-flex flex-col gap-2 items-center justify-center";
export const SPINNER_WRAPPER = "relative flex w-8 h-8";
export const SPINNER_CIRCLE1 =
  "absolute w-full h-full rounded-full border-3 border-b-primary animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent";
export const SPINNER_CIRCLE2 =
  "absolute w-full h-full rounded-full border-3 border-b-primary opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent";

// ---------------------------------------------------------------------------
// Reset-help modal classes
// ---------------------------------------------------------------------------

export const MODAL_BACKDROP =
  "z-50 bg-overlay/50 backdrop-opacity-disabled w-screen h-screen fixed inset-0";
export const MODAL_WRAPPER =
  "flex w-screen fixed inset-0 z-50 overflow-x-auto justify-center h-(--visual-viewport-height) items-end sm:items-center pointer-events-none [--scale-enter:100%] [--scale-exit:100%] [--slide-enter:0px] [--slide-exit:80px] sm:[--scale-enter:100%] sm:[--scale-exit:103%] sm:[--slide-enter:0px] sm:[--slide-exit:0px]";
export const MODAL_BASE =
  "flex flex-col relative z-50 w-full box-border bg-content1 outline-solid outline-transparent mx-1 my-1 sm:mx-6 sm:my-16 max-w-md rounded-large shadow-small overflow-y-hidden pointer-events-auto";
export const MODAL_CLOSE =
  "absolute appearance-none select-none top-1 end-1 p-2 text-foreground-500 rounded-full hover:bg-default-100 active:bg-default-200 tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2";
export const MODAL_HEADER =
  "flex py-4 px-6 flex-initial text-large font-semibold";
export const MODAL_BODY = "flex flex-1 flex-col px-6 py-2 gap-3 pb-6";
export const RESET_BODY = "text-sm text-zinc-600 dark:text-zinc-300";
export const RESET_CODE_ROW = "relative";
export const RESET_CODE =
  "overflow-x-auto rounded-xl bg-zinc-900 p-3 pr-11 text-xs text-zinc-100";
export const RESET_COPY_BUTTON =
  "z-0 group inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny gap-2 rounded-small px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 min-w-8 w-8 h-8 absolute top-2 right-2 text-zinc-400";
export const RESET_FOOTNOTE = "text-xs text-zinc-500";

// ---------------------------------------------------------------------------
// Redirect loader classes
// ---------------------------------------------------------------------------

export const REDIRECT_PAGE =
  "inset-0 flex h-full flex-1 flex-col items-center justify-center";
export const REDIRECT_BACKDROP =
  "fixed left-0 top-0 h-screen w-screen opacity-30 z-0";
export const REDIRECT_SPINNER = "mb-6 animate-spin";
export const REDIRECT_LABEL = "text-lg font-normal text-white";
