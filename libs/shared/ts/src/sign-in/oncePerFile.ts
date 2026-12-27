/** Loads each file once, whoever asks and however often; one that failed is asked for again. */
export function oncePerFile<T>() {
  const loads = new Map<string, Promise<T>>();
  return (url: string, load: (url: string) => Promise<T>): Promise<T> => {
    const known = loads.get(url);
    if (known) return known;
    const file = load(url);
    loads.set(url, file);
    file.catch(() => loads.delete(url));
    return file;
  };
}
