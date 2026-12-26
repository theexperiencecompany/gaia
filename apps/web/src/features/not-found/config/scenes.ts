export const SCENE_IDS = ["box", "map", "pixels", "poster"] as const;
export type SceneId = (typeof SCENE_IDS)[number];

interface SceneCopy {
  title: string;
  description: string;
  /** Its page, its 4s and its finer lines (tokens.css); the posters have no finer lines. */
  colours: { page: string; ink: string; trail?: string };
}

export const SCENES: Readonly<Record<SceneId, SceneCopy>> = {
  box: {
    title: "Nothing in here",
    description: "This page doesn't exist, or it moved.",
    colours: {
      page: "var(--scene-box-page)",
      ink: "var(--scene-box-ink)",
      trail: "var(--scene-box-trail)",
    },
  },
  map: {
    title: "We took a wrong turn",
    description: "This page doesn't exist, or it moved.",
    colours: {
      page: "var(--scene-map-page)",
      ink: "var(--scene-map-ink)",
      trail: "var(--scene-map-trail)",
    },
  },
  pixels: {
    title: "This page fell apart",
    description: "It doesn't exist, or it moved.",
    colours: {
      page: "var(--scene-pixels-page)",
      ink: "var(--scene-pixels-ink)",
      trail: "var(--scene-pixels-trail)",
    },
  },
  poster: {
    title: "This page went missing",
    description: "It was here a minute ago.",
    colours: {
      page: "var(--scene-poster-page)",
      ink: "var(--scene-poster-ink)",
    },
  },
};
