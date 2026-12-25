/** Pointing the desktop app at a GAIA somebody hosts themselves, in the same card. */

import type { ServerHost } from "./host.types";
import { formHtml } from "./way-in";
import { button, type Card, say, wireForm } from "./words";

const LINE = "I’ll run on the GAIA you host.";
const HINT = "The address you open GAIA at in your browser.";

/** Ask for its address. `onBack` leaves for the way in; from a server, the way out is GAIA Cloud. */
export function askForServer(
  card: Card,
  { current, connect }: ServerHost,
  onBack: () => void,
): void {
  const line = current?.isUnreachable
    ? `I can’t reach ${current.origin}. Check that it’s running, then connect again.`
    : LINE;
  const box = document.createElement("div");
  box.className = "door";
  box.innerHTML = `${formHtml(
    `type="text" inputmode="url" placeholder="https://gaia.example.com" autocomplete="url" autocapitalize="off" spellcheck="false" aria-label="Server address"`,
    "Connect",
  )}<div class="terms">${HINT}</div>`;
  const field = box.querySelector("input") as HTMLInputElement;
  field.value = current?.origin ?? "";
  box.append(
    current
      ? button("plain", "Use GAIA Cloud", current.useCloud)
      : button("plain", "Go back", onBack),
  );
  const { section } = say(card.stage, "Your own server", line, box);
  card.onWait(false);
  card.stage.gaia.rest({ mood: "neutral" });
  wireForm(card, section, {
    isReady: (address) => address !== "",
    send: async (address) => {
      const connected = await connect(address);
      if (!connected.ok) return connected.error;
      say(card.stage, "One moment", "Opening your server.");
      return null;
    },
  });
  setTimeout(() => field.focus(), 60);
}
