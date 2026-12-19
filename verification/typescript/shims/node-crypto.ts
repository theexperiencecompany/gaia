/**
 * node:crypto for the two bot log helpers that load it, and nothing else (loader/register.mjs).
 *
 * logger.ts hashes identifiers for log lines (hashLogIdentifier) and wide-events.ts mints a
 * trace id for its log boundary. Both values only ever reach a log line, never a decision the
 * models check, so a deterministic digest keeps the checked behaviour while giving every run
 * the same state. Any other algorithm or encoding throws, so a new caller cannot lean on it.
 */

const SUPPORTED_ALGORITHM = "sha256";
const SUPPORTED_ENCODING = "hex";
const DIGEST_HEX_LENGTH = 64;
const FIXED_UUID = "00000000-0000-4000-8000-000000000000";

const unsupported = (what: string): never => {
  throw new Error(`verification shim node:crypto does not implement ${what}`);
};

/** A stable stand-in for a digest: the same text always gives the same 64 hex digits. */
const digestOf = (text: string): string => {
  let hash = 0;
  for (let index = 0; index < text.length; index += 1) {
    hash = (hash * 31 + text.charCodeAt(index)) % 65536;
  }
  return hash
    .toString(16)
    .padStart(4, "0")
    .repeat(DIGEST_HEX_LENGTH / 4);
};

interface Digest {
  update: (data: string) => Digest;
  digest: (encoding: string) => string;
}

const createDigest = (algorithm: string, key: string): Digest => {
  if (algorithm !== SUPPORTED_ALGORITHM)
    unsupported(`the ${algorithm} algorithm`);
  let text = key;
  const digest: Digest = {
    update: (data) => {
      if (typeof data !== "string") unsupported("hashing non-string data");
      text += data;
      return digest;
    },
    digest: (encoding) =>
      encoding === SUPPORTED_ENCODING
        ? digestOf(text)
        : unsupported(`${encoding} digests`),
  };
  return digest;
};

export const createHash = (algorithm: string): Digest =>
  createDigest(algorithm, "");

export const createHmac = (algorithm: string, key: string): Digest =>
  createDigest(algorithm, `${key}:`);

export const randomUUID = (): string => FIXED_UUID;
