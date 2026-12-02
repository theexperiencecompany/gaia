// Node preload for connector calls: let axios use the egress proxy Node already tunnels through.
// axios reads HTTPS_PROXY itself and rewrites an https request into a forward-proxy one: the
// proxy as the host, the absolute target URL as the path, the target as the Host header. Node's
// env proxy agent refuses that Host mismatch, and the proxy, which only allows CONNECT, refuses
// the forward request. Undo the rewrite so the request is the plain https one Node tunnels.
const http = require("node:http");
const https = require("node:https");

const HTTPS_TARGET = /^https:\/\//i;

function isForwardedHttpsRequest(options) {
  return (
    options !== null &&
    typeof options === "object" &&
    !(options instanceof URL) &&
    typeof options.path === "string" &&
    HTTPS_TARGET.test(options.path)
  );
}

function asDirectHttpsRequest(options) {
  const target = new URL(options.path);
  const headers = Object.fromEntries(
    Object.entries(options.headers ?? {}).filter(([name]) => name.toLowerCase() !== "host"),
  );
  // An http.Agent (axios's httpAgent) cannot serve https: drop it so Node's own agent tunnels.
  const { agent, ...rest } = options;
  return {
    ...rest,
    ...(agent instanceof https.Agent ? { agent } : {}),
    protocol: "https:",
    hostname: target.hostname,
    host: target.hostname,
    port: target.port || 443,
    path: target.pathname + target.search,
    headers,
  };
}

const request = http.request;
http.request = function gaiaRequest(...args) {
  const [first, ...rest] = args;
  if (isForwardedHttpsRequest(first)) {
    return https.request(asDirectHttpsRequest(first), ...rest);
  }
  return request.apply(this, args);
};
