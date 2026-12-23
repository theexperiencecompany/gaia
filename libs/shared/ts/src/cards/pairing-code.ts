/** Holds the tunnel open so GAIA can reach the configured servers. */
export const BRIDGE_UP_COMMAND = "gaia bridge up";

/**
 * The daemon prints its pairing code as two groups of four, e.g. "ABCD-2345".
 * Mirrors USER_CODE_LENGTH in `apps/api/app/constants/device_bridge.py`.
 */
export const PAIRING_CODE_LENGTH = 8;
export const PAIRING_CODE_GROUP_LENGTH = PAIRING_CODE_LENGTH / 2;
export const PAIRING_CODE_SEPARATOR = "-";

/**
 * Accepts only the characters the API draws codes from — its alphabet omits
 * I, O, 0 and 1 so they can't be misread off a terminal.
 * Mirrors USER_CODE_ALPHABET in `apps/api/app/constants/device_bridge.py`.
 */
export const PAIRING_CODE_PATTERN = "^[A-HJ-NP-Za-hj-np-z2-9]*$";

/**
 * Normalize a raw pairing code (from the `?code=` param or a paste) into the
 * separator-less, uppercase digits the code field holds. Strips the separator
 * the daemon prints (e.g. "NS2V-YC5S" -> "NS2VYC5S") so a code copied straight
 * from chat pastes cleanly.
 */
export function normalizePairingCode(raw: string): string {
  return raw
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, PAIRING_CODE_LENGTH);
}

/**
 * Re-insert the separator the approve API expects (e.g. "NS2VYC5S" ->
 * "NS2V-YC5S"). Input is the separator-less digits from normalizePairingCode.
 */
export function toApiPairingCode(digits: string): string {
  return `${digits.slice(0, PAIRING_CODE_GROUP_LENGTH)}${PAIRING_CODE_SEPARATOR}${digits.slice(PAIRING_CODE_GROUP_LENGTH)}`;
}
