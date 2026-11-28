import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

/**
 * The preview's code-fence highlighter: a small JavaScript/TypeScript
 * tokenizer that emits the same `hljs-*` spans `rehype-highlight` produces for
 * the constructs the form's sample content uses (keywords, a function title
 * and its parameters, strings with `${}` substitutions, comments and numbers).
 *
 * It is not a general highlighter. A fence in another language renders as
 * plain text, and the token classes it does emit are the ones the highlight
 * theme in `globals.css` styles.
 */

interface Piece {
  readonly text: string;
  readonly className?: string;
  readonly children?: readonly Piece[];
}

const KEYWORDS = new Set([
  "as",
  "async",
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "default",
  "delete",
  "do",
  "else",
  "export",
  "extends",
  "false",
  "finally",
  "for",
  "from",
  "function",
  "if",
  "import",
  "in",
  "instanceof",
  "let",
  "new",
  "null",
  "of",
  "return",
  "static",
  "super",
  "switch",
  "this",
  "throw",
  "true",
  "try",
  "typeof",
  "undefined",
  "var",
  "void",
  "while",
  "yield",
]);

const isIdentifierStart = (char: string): boolean => /[A-Za-z_$]/.test(char);
const isIdentifier = (char: string): boolean => /[A-Za-z0-9_$]/.test(char);
const isDigit = (char: string): boolean => /[0-9]/.test(char);

const readString = (source: string, start: number): number => {
  const quote = source[start];
  let index = start + 1;
  while (index < source.length) {
    if (source[index] === "\\") {
      index += 2;
      continue;
    }
    if (source[index] === quote) return index + 1;
    index += 1;
  }
  return index;
};

const readTemplate = (
  source: string,
  start: number,
): { readonly pieces: readonly Piece[]; readonly end: number } => {
  const pieces: Piece[] = [];
  let text = "`";
  let index = start + 1;
  while (index < source.length) {
    const char = source[index];
    if (char === "\\") {
      text += source.slice(index, index + 2);
      index += 2;
      continue;
    }
    if (char === "`") {
      text += "`";
      index += 1;
      break;
    }
    if (char === "$" && source[index + 1] === "{") {
      let close = index + 2;
      let depth = 1;
      while (close < source.length && depth > 0) {
        if (source[close] === "{") depth += 1;
        if (source[close] === "}") depth -= 1;
        close += 1;
      }
      if (text !== "") {
        pieces.push({ text });
        text = "";
      }
      pieces.push({
        text: source.slice(index, close),
        className: "hljs-subst",
      });
      index = close;
      continue;
    }
    text += char;
    index += 1;
  }
  if (text !== "") pieces.push({ text });
  return { pieces, end: index };
};

/**
 * `highlightJs` returns the fence as pieces; `source` is the fence body with
 * its final newline stripped, as `react-markdown` passes it.
 */
const tokenize = (source: string): readonly Piece[] => {
  const pieces: Piece[] = [];
  let text = "";
  let index = 0;
  let expectTitle = false;
  let expectParams = false;

  const flush = () => {
    if (text !== "") {
      pieces.push({ text });
      text = "";
    }
  };
  const push = (piece: Piece) => {
    flush();
    pieces.push(piece);
  };

  while (index < source.length) {
    const char = source[index];

    if (char === "/" && source[index + 1] === "/") {
      const end = source.indexOf("\n", index);
      const stop = end === -1 ? source.length : end;
      push({ text: source.slice(index, stop), className: "hljs-comment" });
      index = stop;
      continue;
    }

    if (char === "/" && source[index + 1] === "*") {
      const end = source.indexOf("*/", index + 2);
      const stop = end === -1 ? source.length : end + 2;
      push({ text: source.slice(index, stop), className: "hljs-comment" });
      index = stop;
      continue;
    }

    if (char === '"' || char === "'") {
      const end = readString(source, index);
      push({ text: source.slice(index, end), className: "hljs-string" });
      index = end;
      continue;
    }

    if (char === "`") {
      const template = readTemplate(source, index);
      push({
        text: "",
        className: "hljs-string",
        children: template.pieces,
      });
      index = template.end;
      continue;
    }

    if (isDigit(char)) {
      let end = index + 1;
      while (end < source.length && /[0-9._]/.test(source[end])) end += 1;
      push({ text: source.slice(index, end), className: "hljs-number" });
      index = end;
      continue;
    }

    if (isIdentifierStart(char)) {
      let end = index + 1;
      while (end < source.length && isIdentifier(source[end])) end += 1;
      const word = source.slice(index, end);
      if (KEYWORDS.has(word)) {
        push({ text: word, className: "hljs-keyword" });
        expectTitle = word === "function";
      } else if (expectTitle) {
        push({ text: word, className: "hljs-title function_" });
        expectTitle = false;
        expectParams = true;
      } else {
        text += word;
      }
      index = end;
      continue;
    }

    if (expectParams && char === "(") {
      const close = source.indexOf(")", index);
      if (close !== -1) {
        text += "(";
        push({
          text: source.slice(index + 1, close),
          className: "hljs-params",
        });
        text += ")";
        index = close + 1;
        expectParams = false;
        continue;
      }
    }

    if (expectParams && char !== " ") expectParams = false;

    text += char;
    index += 1;
  }

  flush();
  return pieces;
};

const renderPieces = <Msg>(
  h: H<Msg>,
  pieces: readonly Piece[],
): View.Children<Msg, never> =>
  pieces.map((piece, index) => {
    const key = String(index);
    if (piece.children !== undefined) {
      return h.span
        .key(key)
        .class(piece.className ?? "")
        .children(renderPieces(h, piece.children));
    }
    if (piece.className === undefined) return piece.text;
    return h.span.key(key).class(piece.className).children(piece.text);
  });

const JS_LANGUAGES = new Set([
  "js",
  "jsx",
  "javascript",
  "mjs",
  "cjs",
  "ts",
  "tsx",
  "typescript",
]);

/** One fenced block's body, highlighted when the fence names JS or TS. */
export const highlightedCode = <Msg>(
  h: H<Msg>,
  language: string | undefined,
  value: string,
): View.Children<Msg, never> =>
  language !== undefined && JS_LANGUAGES.has(language.toLowerCase())
    ? renderPieces(h, tokenize(value))
    : [value];
