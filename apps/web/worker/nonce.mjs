/** The nonce-based Content-Security-Policy, stamped on each response after any cache. */

const ENFORCED_CSP = "content-security-policy";
const REPORT_ONLY_CSP = "content-security-policy-report-only";
let reportedBadCspMode = false;

function randomNonce() {
  return btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(12))));
}

/** CSP_MODE (wrangler var) picks enforce or report-only; an unknown value stays report-only, the side that cannot break pages. */
function cspHeaderName(env) {
  if (env.CSP_MODE === "enforce") return ENFORCED_CSP;
  if (env.CSP_MODE !== "report-only" && !reportedBadCspMode) {
    reportedBadCspMode = true;
    console.error(`edge-worker: CSP_MODE must be enforce or report-only, got ${env.CSP_MODE}; serving report-only`);
  }
  return REPORT_ONLY_CSP;
}

const isScriptSrc = (directive) => directive.trim().startsWith("script-src ");

/** The CSP header whose policy has script-src; a policy without one (the sandbox proxy's frame-ancestors) is never touched. */
const scriptPolicyHeader = (headers) =>
  [REPORT_ONLY_CSP, ENFORCED_CSP].find((name) => (headers.get(name) ?? "").split(";").some(isScriptSrc));

/** Nonce every inline script and add the nonce to script-src, so 'unsafe-inline' no longer applies; external scripts stay on the origin allowlist. */
export function withScriptNonce(response, env) {
  if (!(response.headers.get("content-type") ?? "").includes("text/html")) return response;
  const header = scriptPolicyHeader(response.headers);
  const policy = header && response.headers.get(header);
  // A response from WORKER_SELF_REFERENCE already passed through here and carries its nonce.
  if (!policy || policy.includes("'nonce-")) return response;
  const nonce = randomNonce();
  const nonced = new Response(response.body, response);
  nonced.headers.delete(header);
  nonced.headers.append(
    cspHeaderName(env),
    policy
      .split(";")
      .map((directive) => (isScriptSrc(directive) ? `${directive} 'nonce-${nonce}'` : directive))
      .join(";"),
  );
  return new HTMLRewriter()
    .on("script:not([src])", { element: (script) => script.setAttribute("nonce", nonce) })
    .transform(nonced);
}
