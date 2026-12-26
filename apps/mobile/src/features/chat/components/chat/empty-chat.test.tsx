import { expect, it } from "vitest";
import { emptyChat } from "./empty-chat";

const asked = { isSuccess: false, isError: false, isFetching: true };
const failed = { isSuccess: false, isError: true, isFetching: false };

it("an old chat that could not be loaded says so, and does not pass for a new one", () => {
  expect(emptyChat(false, asked)).toBe("loading");
  expect(emptyChat(false, failed)).toBe("failed");
  expect(emptyChat(false, { ...failed, isFetching: true })).toBe("loading");
});

it("a new chat asks the server for nothing, and one that came with no messages is as good as new", () => {
  expect(emptyChat(true, { ...asked, isFetching: false })).toBe("new");
  expect(emptyChat(false, { ...asked, isSuccess: true })).toBe("new");
});
