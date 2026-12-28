// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { VideoBlockView } from "@/config/openui/components/VideoBlockView";

function renderVideo(src: string) {
  const { container } = render(<VideoBlockView src={src} />);
  return {
    frame: container.querySelector("iframe")?.getAttribute("src"),
    video: container.querySelector("video")?.getAttribute("src"),
  };
}

const YOUTUBE = "https://www.youtube.com/embed/dQw4w9WgXcQ";
const VIMEO = "https://player.vimeo.com/video/76979871";

describe("VideoBlockView", () => {
  it.each([
    ["https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10", YOUTUBE],
    ["https://youtube.com/watch?list=x&v=dQw4w9WgXcQ", YOUTUBE],
    ["https://m.youtube.com/watch?v=dQw4w9WgXcQ", YOUTUBE],
    ["https://youtu.be/dQw4w9WgXcQ?t=10", YOUTUBE],
    ["https://www.youtube.com/embed/dQw4w9WgXcQ?autoplay=1", YOUTUBE],
    ["https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ", YOUTUBE],
    ["https://vimeo.com/76979871", VIMEO],
    ["https://www.vimeo.com/76979871?share=copy", VIMEO],
    ["https://player.vimeo.com/video/76979871", VIMEO],
    [
      "https://player.vimeo.com/video/76979871?h=8272103f6e",
      `${VIMEO}?h=8272103f6e`,
    ],
    ["https://vimeo.com/76979871/8272103f6e", `${VIMEO}?h=8272103f6e`],
    ["https://www.youtube.com/shorts/dQw4w9WgXcQ", YOUTUBE],
  ])("frames %s as its provider's own player", (src, player) => {
    expect(renderVideo(src)).toEqual({ frame: player, video: undefined });
  });

  it.each([
    "https://evil.example/youtube.com",
    "https://evil.example/?u=vimeo.com",
    "https://youtube.com.evil.example/embed/dQw4w9WgXcQ",
    "https://notyoutube.com/watch?v=dQw4w9WgXcQ",
    "https://www.youtube.com/redirect?q=https://evil.example",
    "https://www.youtube.com/watch?v=../../redirect",
    "https://vimeo.com/76979871abc",
    "javascript:alert('youtube.com')",
  ])("never frames %s", (src) => {
    expect(renderVideo(src).frame).toBeUndefined();
  });

  it("plays a video file itself", () => {
    const src = "https://cdn.example/clip.mp4";
    expect(renderVideo(src)).toEqual({ frame: undefined, video: src });
  });
});
