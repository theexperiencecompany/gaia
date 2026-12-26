/** What a chat without rows is: a new one, or an old one still coming or that did not come. */
export type EmptyChat = "new" | "loading" | "failed";

interface OpenedChat {
  isSuccess: boolean;
  isError: boolean;
  isFetching: boolean;
}

/** An old chat that did not come must not look like a new, empty one. */
export function emptyChat(isNew: boolean, opened: OpenedChat): EmptyChat {
  if (isNew || opened.isSuccess) return "new";
  return opened.isError && !opened.isFetching ? "failed" : "loading";
}
