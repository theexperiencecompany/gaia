import { describe, expect, it } from "vitest";
import { nativeClasses } from "./native-classes";

describe("nativeClasses", () => {
  it("lays a web flex container out as a row, and leaves an explicit column alone", () => {
    expect(nativeClasses("flex gap-2").box).toBe("flex flex-row gap-2");
    expect(nativeClasses("flex flex-col gap-2").box).toBe(
      "flex flex-col gap-2",
    );
  });

  it("sends text styles down to the text and keeps box styles on the box", () => {
    expect(
      nativeClasses("rounded-2xl p-4 text-sm font-medium text-zinc-400"),
    ).toEqual({
      box: "rounded-2xl p-4",
      text: "text-sm font-medium text-zinc-400",
      lines: undefined,
      columns: undefined,
      overlap: undefined,
      divider: undefined,
    });
  });

  it("turns a divided list into a line above each later child", () => {
    const { box, divider } = nativeClasses("p-2 divide-y divide-zinc-700");
    expect(box).toBe("p-2");
    expect(divider).toBe("border-t border-zinc-700");
  });

  it("drops pointer-only styles", () => {
    expect(
      nativeClasses(
        "bg-zinc-800 hover:bg-zinc-700 cursor-pointer transition-colors",
      ).box,
    ).toBe("bg-zinc-800");
  });

  it("shows what web reveals on hover, since a phone cannot hover", () => {
    expect(nativeClasses("opacity-0 group-hover:opacity-100").box).toBe("");
  });

  it("keeps a screen-wide card inside the chat's margins", () => {
    expect(nativeClasses("w-screen max-w-2xl").box).toBe("w-full");
  });

  it("gives every full-width card the same width, whatever desktop caps it at", () => {
    expect(nativeClasses("w-full max-w-xs p-4").box).toBe("w-full p-4");
    expect(nativeClasses("w-full max-w-96").box).toBe("w-full");
    expect(nativeClasses("w-full max-w-(--breakpoint-sm)").box).toBe("w-full");
  });

  it("keeps a cap on something narrower than a card", () => {
    expect(nativeClasses("max-w-32").box).toBe("max-w-32");
  });

  it("turns sibling spacing into a gap", () => {
    expect(nativeClasses("space-y-2").box).toBe("gap-2");
    expect(nativeClasses("flex space-x-1.5").box).toBe("flex flex-row gap-1.5");
  });

  it("reports how far overlapping siblings slide under each other", () => {
    const { box, overlap } = nativeClasses("flex -space-x-3");
    expect({ box, overlap }).toEqual({ box: "flex flex-row", overlap: 12 });
  });

  it("limits lines where web clamps", () => {
    expect(nativeClasses("truncate text-sm").lines).toBe(1);
    expect(nativeClasses("line-clamp-2").lines).toBe(2);
  });

  it("shrinks fit-content boxes to their content", () => {
    expect(nativeClasses("inline-flex px-2").box).toBe(
      "flex self-start flex-row px-2",
    );
    expect(nativeClasses("w-fit p-4").box).toBe("self-start p-4");
  });

  it("never lets a desktop width overflow the phone", () => {
    expect(nativeClasses("min-w-[400px] p-4").box).toBe("w-full p-4");
    expect(nativeClasses("w-fit min-w-[400px]").box).toBe("w-full");
  });

  it("reports a grid's columns instead of a grid a phone cannot draw", () => {
    const { box, columns } = nativeClasses("mt-2 grid grid-cols-3 gap-2");
    expect({ box, columns }).toEqual({ box: "mt-2 gap-2", columns: 3 });
  });
});
