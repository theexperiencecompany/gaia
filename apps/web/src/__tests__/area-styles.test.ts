import { expect, it } from "vitest";
import { areaOfPath } from "@/components/layout/AreaStyles";

it.each([
  ["/", "marketing"],
  ["/use-cases", "marketing"],
  ["/marketplace", "directory"],
  ["/marketplace/gmail", "directory"],
  ["/blog/some-post", "directory"],
  ["/integrations/marketplace", "app"],
  ["/a-guide-with-no-folder-of-its-own", "content"],
])("%s keeps the %s stylesheet on", (path, area) => {
  expect(areaOfPath(path)).toBe(area);
});
