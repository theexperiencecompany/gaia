/**
 * The checker cannot read the host's Buffer, which the bot logger uses to size a log line
 * (logger.ts). A model that reaches that logger installs this one: a Buffer that sizes text as
 * one byte per character, which only decides whether a log line is shortened, never a result
 * a model checks.
 */

export const installBuffer = (): void => {
  Object.defineProperty(globalThis, "Buffer", {
    value: { byteLength: (text: string): number => text.length },
    configurable: true,
    writable: true,
  });
};
