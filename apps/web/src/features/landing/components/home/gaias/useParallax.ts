import { type RefObject, useEffect } from "react";

/** Only for a mouse, and not for people who ask for less motion. */
const WANTS_IT = "(hover: hover) and (prefers-reduced-motion: no-preference)";

/** Slide each `data-drift` layer inside the element by its own share of where the pointer is in the window. */
export function useParallax(sceneRef: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const scene = sceneRef.current;
    if (!scene || !window.matchMedia(WANTS_IT).matches) return;
    const layers = [...scene.querySelectorAll<HTMLElement>("[data-drift]")];
    let frame = 0;
    let pointer = { x: 0, y: 0 };
    const slide = () => {
      frame = 0;
      const x = 0.5 - pointer.x / window.innerWidth;
      const y = 0.5 - pointer.y / window.innerHeight;
      for (const layer of layers) {
        const drift = Number(layer.dataset.drift);
        layer.style.transform = `translate3d(${x * drift}px, ${y * drift}px, 0)`;
      }
    };
    const onMove = (event: PointerEvent) => {
      // Nobody sees it slide once it is scrolled away.
      if (window.scrollY > scene.offsetHeight) return;
      pointer = { x: event.clientX, y: event.clientY };
      frame ||= requestAnimationFrame(slide);
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      cancelAnimationFrame(frame);
    };
  }, [sceneRef]);
}
