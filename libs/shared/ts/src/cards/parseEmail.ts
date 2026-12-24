export function parseEmail(from: string | undefined): {
  name: string;
  email: string;
} {
  if (!from)
    return {
      name: "",
      email: "",
    };

  const open = from.indexOf("<");
  const hasAddress =
    open !== -1 && from.endsWith(">") && open < from.length - 2;
  const name = hasAddress ? from.slice(0, open) : from;
  return {
    name: name.trim().replace(/^"|"$/g, ""),
    email: hasAddress ? from.slice(open + 1, -1) : "",
  };
}
