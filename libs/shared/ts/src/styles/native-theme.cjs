const fs = require("node:fs");
const path = require("node:path");

/** The end of the parenthesis that opens just before `from`. */
function closingParen(text, from) {
  let depth = 1;
  for (let i = from; i < text.length; i += 1) {
    if (text[i] === "(") depth += 1;
    if (text[i] === ")") depth -= 1;
    if (depth === 0) return i;
  }
  throw new Error(`unclosed light-dark(): ${text}`);
}

function splitAtTopComma(text) {
  let depth = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === "(") depth += 1;
    if (text[i] === ")") depth -= 1;
    if (text[i] === "," && depth === 0)
      return { light: text.slice(0, i).trim(), dark: text.slice(i + 1).trim() };
  }
  throw new Error(`light-dark() needs two values: ${text}`);
}

/** One theme's side of a value that may hold light-dark() anywhere in it. */
function sideOf(value, theme) {
  const call = "light-dark(";
  const start = value.indexOf(call);
  if (start === -1) return value;
  const from = start + call.length;
  const end = closingParen(value, from);
  const side = splitAtTopComma(value.slice(from, end))[theme];
  return sideOf(value.slice(0, start) + side + value.slice(end + 1), theme);
}

/**
 * The shared colour table as the phone's styling library takes it. uniwind reads a variable
 * holding light-dark() as black, so each side goes under the theme it belongs to.
 */
function toNativeTheme(css) {
  const variables = [
    ...css
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .matchAll(/(--[\w-]+):\s*([^;]+);/g),
  ].map(([, name, value]) => [name, value.replace(/\s+/g, " ").trim()]);
  const block = (theme, entries) =>
    entries.map(([name, value]) => `${name}: ${sideOf(value, theme)};`).join("\n");
  const themed = variables.filter(([, value]) => value.includes("light-dark("));
  return `@theme static {
${block("dark", variables)}
}
@layer theme {
  :root {
    @variant light {
${block("light", themed)}
    }
    @variant dark {
${block("dark", themed)}
    }
  }
}
`;
}

/** Writes the phone's theme from the shared table and any of its own; metro.config.js runs it, so it is never stale. */
function writeNativeTheme(sources, target) {
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(
    target,
    sources.map((file) => toNativeTheme(fs.readFileSync(file, "utf8"))).join("\n"),
  );
}

module.exports = { toNativeTheme, writeNativeTheme };
