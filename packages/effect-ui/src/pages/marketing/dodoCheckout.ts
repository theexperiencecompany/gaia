import { loadScript } from "../../services/loadScript";

/**
 * The Dodo checkout overlay, the same SDK and options
 * `apps/web/src/features/pricing/lib/dodoOverlay.ts` configures.
 *
 * React imports the SDK as `dodopayments-checkout`; this package cannot depend
 * on the host's `node_modules`, so it loads the package's published UMD build
 * and talks to the global it installs. The version is pinned to the one
 * `apps/web/package.json` resolves.
 *
 * The SDK is a module-level singleton with one `onEvent` callback, so it is
 * initialized once and the callback re-dispatches every event as a document
 * `CustomEvent`, which is what the page's subscription reads.
 */

const SDK_URL =
  "https://cdn.jsdelivr.net/npm/dodopayments-checkout@1.9.9/dist/index.js";

/** The document event every overlay lifecycle event is re-dispatched on. */
export const CHECKOUT_EVENT = "gaia:checkout";

export interface CheckoutEventDetail {
  readonly event_type: string;
}

export const isCheckoutEventDetail = (
  value: unknown,
): value is CheckoutEventDetail =>
  typeof value === "object" &&
  value !== null &&
  typeof (value as { event_type?: unknown }).event_type === "string";

interface CheckoutOptions {
  readonly payButtonText: string;
  readonly showSecurityBadge: boolean;
  readonly showTimer: boolean;
  readonly themeConfig: {
    readonly radius: string;
    readonly dark: Readonly<Record<string, string>>;
  };
}

// `CHECKOUT_OPTIONS` from the React lib, unchanged: the overlay is GAIA's.
const CHECKOUT_OPTIONS: CheckoutOptions = {
  payButtonText: "Subscribe",
  showSecurityBadge: true,
  showTimer: false,
  themeConfig: {
    radius: "16px",
    dark: {
      bgPrimary: "#18181b",
      bgSecondary: "#27272a",
      borderPrimary: "#3f3f46",
      borderSecondary: "#27272a",
      textPrimary: "#fafafa",
      textSecondary: "#a1a1aa",
      textPlaceholder: "#71717a",
      textError: "#f87171",
      textSuccess: "#4ade80",
      buttonPrimary: "#00bbff",
      buttonPrimaryHover: "#33c9ff",
      buttonTextPrimary: "#000000",
      buttonSecondary: "#27272a",
      buttonSecondaryHover: "#3f3f46",
      buttonTextSecondary: "#fafafa",
      inputFocusBorder: "#00bbff",
    },
  },
};

interface DodoCheckoutSdk {
  readonly Initialize: (config: {
    readonly mode: "test" | "live";
    readonly theme: "dark";
    readonly displayType: "overlay";
    readonly onEvent: (event: CheckoutEventDetail) => void;
  }) => void;
  readonly Checkout: {
    readonly open: (options: {
      readonly checkoutUrl: string;
      readonly options: CheckoutOptions;
    }) => void;
    readonly close: () => void;
  };
}

const sdkGlobal = (): DodoCheckoutSdk | undefined => {
  const holder = (
    globalThis as {
      DodoPaymentsCheckout?: { DodoPayments?: DodoCheckoutSdk };
    }
  ).DodoPaymentsCheckout;
  return holder?.DodoPayments;
};

/**
 * Which environment the session lives in. Dodo's session URL names it, so the
 * mode cannot disagree with the session the server minted.
 */
const modeOf = (checkoutUrl: string): "test" | "live" => {
  try {
    return new URL(checkoutUrl).hostname.startsWith("test.") ? "test" : "live";
  } catch {
    return "live";
  }
};

let loaded: DodoCheckoutSdk | null = null;
let initialized = false;

const sdk = async (): Promise<DodoCheckoutSdk> => {
  if (loaded !== null) return loaded;
  await loadScript(SDK_URL);
  const found = sdkGlobal();
  if (found === undefined) {
    throw new Error("The checkout script did not install its SDK");
  }
  loaded = found;
  return found;
};

const dispatch = (detail: CheckoutEventDetail): void => {
  if (typeof document === "undefined") return;
  document.dispatchEvent(
    new CustomEvent<CheckoutEventDetail>(CHECKOUT_EVENT, {
      detail,
    }),
  );
};

/** Opens the overlay over the page. Events arrive on `CHECKOUT_EVENT`. */
export const openCheckout = async (checkoutUrl: string): Promise<void> => {
  const client = await sdk();
  if (!initialized) {
    client.Initialize({
      mode: modeOf(checkoutUrl),
      theme: "dark",
      displayType: "overlay",
      onEvent: (event) => dispatch({ event_type: event.event_type }),
    });
    initialized = true;
  }
  client.Checkout.open({ checkoutUrl, options: CHECKOUT_OPTIONS });
};

/** Closes the overlay once the payment is confirmed, as React does. */
export const closeCheckout = (): void => {
  if (loaded === null || !initialized) return;
  loaded.Checkout.close();
};
