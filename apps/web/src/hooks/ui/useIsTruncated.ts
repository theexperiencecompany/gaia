import { useEffect, useState } from "react";

/** Whether an element's text overflows its box, measured again whenever the box resizes or the text changes. */
export function useIsTruncated<T extends HTMLElement>(
  overflows: (element: T) => boolean,
  text: string,
) {
  const [element, setElement] = useState<T | null>(null);
  const [isTruncated, setIsTruncated] = useState(false);

  // text is a dependency because a new text can overflow a box that keeps its size.
  useEffect(() => {
    if (!element) return;
    const measure = () => setIsTruncated(overflows(element));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element, overflows, text]);

  return { ref: setElement, isTruncated };
}
