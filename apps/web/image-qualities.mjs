/**
 * The image qualities the resizer may be asked for; Next 16 rejects any other.
 * Plain-js on purpose: `next.config.mjs` (Node) imports it and cannot load TS.
 */

export const DEFAULT_IMAGE_QUALITY = 75;

export const IMAGE_QUALITIES = [DEFAULT_IMAGE_QUALITY];
