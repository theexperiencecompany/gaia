export const SCENE_IDS = ["box", "map", "pixels", "poster"] as const;
export type SceneId = (typeof SCENE_IDS)[number];

interface SceneCopy {
  title: string;
  description: string;
}

export const SCENES: Readonly<Record<SceneId, SceneCopy>> = {
  box: {
    title: "Nothing in here",
    description: "This page doesn't exist, or it moved.",
  },
  map: {
    title: "We took a wrong turn",
    description: "This page doesn't exist, or it moved.",
  },
  pixels: {
    title: "This page fell apart",
    description: "It doesn't exist, or it moved.",
  },
  poster: {
    title: "This page went missing",
    description: "It was here a minute ago.",
  },
};
