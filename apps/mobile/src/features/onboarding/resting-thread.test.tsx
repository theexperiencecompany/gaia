import type { View } from "react-native";
import { describe, expect, it, vi } from "vitest";
import { RestingThread } from "./resting-thread";

const HEADER = 100;
const VIEWPORT = 700;

type Around = Parameters<RestingThread["surroundWith"]>[0];

/** A view `height` tall, whose place in the thread is always the top. */
const rowOf = (height: number) =>
  ({
    measureLayout: (
      _content: unknown,
      onMeasured: (x: number, y: number, w: number, h: number) => void,
    ) => onMeasured(0, 0, 390, height),
  }) as unknown as View;

/** A thread at rest at its top, showing one question. */
async function restOn(questionHeight: number) {
  const thread = new RestingThread();
  const at = { offset: 0 };
  const onReading = vi.fn();
  const go = vi.fn();
  thread.surroundWith({
    mover: {
      offset: { get: () => at.offset },
      rest: { get: () => 0 },
      go,
      stop: vi.fn(),
      setReveal: vi.fn(),
      markPlace: vi.fn(),
    },
    motion: { isStill: false },
    headerSpace: HEADER,
    footerRest: 34,
    reservedFooter: 0,
    onReading,
  } as unknown as Around);
  thread.setContent({} as View);
  thread.addRow({
    view: rowOf(questionHeight),
    canStart: true,
    place: { set: vi.fn() } as never,
  });
  thread.onViewport(VIEWPORT);
  await Promise.resolve();
  go.mockClear();
  const scrollBy = (distance: number) => {
    thread.onDragStart();
    at.offset = distance;
    thread.onDragEnd();
  };
  return { scrollBy, onReading, go };
}

describe("letting go of the thread near its resting place", () => {
  it("goes back when everything was in view", async () => {
    const { scrollBy, onReading, go } = await restOn(200);
    scrollBy(40);
    expect(onReading).toHaveBeenLastCalledWith(false);
    expect(go).toHaveBeenLastCalledWith(
      0,
      expect.anything(),
      expect.anything(),
      false,
    );
  });

  it("stays when they scrolled to an end that rests under the footer", async () => {
    const { scrollBy, onReading, go } = await restOn(590);
    scrollBy(40);
    expect(onReading).toHaveBeenLastCalledWith(true);
    expect(go).not.toHaveBeenCalled();
  });

  it("goes back from a pull the other way, whatever is under the footer", async () => {
    const { scrollBy, onReading } = await restOn(590);
    scrollBy(-40);
    expect(onReading).toHaveBeenLastCalledWith(false);
  });
});
