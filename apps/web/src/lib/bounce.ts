const BOUNCE: Keyframe[] = [
  { transform: "none", easing: "ease-out" },
  { transform: "translateY(4%) scale(1.1, 0.88)", offset: 0.14 },
  { transform: "translateY(-34%) scale(0.95, 1.06)", offset: 0.42 },
  { transform: "translateY(2%) scale(1.07, 0.93)", offset: 0.7 },
  { transform: "translateY(-7%)", offset: 0.85 },
  { transform: "none" },
];

/** Squash, jump and land, like something soft that was poked. Nothing for people who ask for less motion. */
export function bounce(element: HTMLElement | null) {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  element?.animate(BOUNCE, { duration: 620 });
}
