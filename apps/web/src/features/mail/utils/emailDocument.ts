/** An image, or a CSS background, that a sanitized email loads from another site. */
const REMOTE_IMAGE =
  /\b(?:src|background|poster)="\s*(?:https?:)?\/\/|\bsrcset="[^"]*\/\/|\burl\((?:\s|"|'|&quot;)*(?:https?:)?\/\//i;

export function hasRemoteImages(content: string): boolean {
  return REMOTE_IMAGE.test(content);
}

/** The page an email is framed in: no script, no form, and no request until its images are allowed. */
export function emailDocument(content: string, showsImages: boolean): string {
  const imageSources = showsImages ? "data: https: http:" : "data:";
  // A link without the click listener must have nowhere to go, so every one targets a new tab the sandbox refuses.
  return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src ${imageSources}; form-action 'none'; base-uri 'none'">
<meta name="referrer" content="no-referrer"><base target="_blank">
<style>html{overflow-x:auto}body{margin:0;display:flow-root}</style>
</head><body>${content}</body></html>`;
}
