/**
 * Loads one external script per page, the way a third-party widget's snippet
 * does. Two providers the React app imports as npm packages (Dodo checkout and
 * Cloudflare Turnstile) are browser globals here, because this package cannot
 * depend on the host's `node_modules`.
 *
 * A failed load is retried on the next call: the promise is dropped so a
 * flaky network does not leave the page permanently broken.
 */

const pending = new Map<string, Promise<void>>();

export const loadScript = (src: string): Promise<void> => {
  const started = pending.get(src);
  if (started !== undefined) return started;

  if (typeof document === "undefined") {
    return Promise.reject(new Error(`${src} needs a document to load`));
  }

  // Someone else (a React page in the same document) may have loaded it.
  if (document.querySelector(`script[src="${src}"]`) !== null) {
    return Promise.resolve();
  }

  const promise = new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    script.addEventListener("load", () => resolve());
    script.addEventListener("error", () => {
      pending.delete(src);
      script.remove();
      reject(new Error(`${src} could not load`));
    });
    document.head.append(script);
  });

  pending.set(src, promise);
  return promise;
};
