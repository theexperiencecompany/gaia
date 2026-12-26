/**
 * Runs each live browser session's host in a Cloudflare Container of its own.
 *
 * /hosts/<id>/<path> is one container, and <path> is the browser host's own API
 * (apps/api/app/browser_host/server.py). The caller picks a fresh random id, and only
 * opening a session starts its container. The host is told this address as its own, so
 * the CDP and live-view URLs it hands out come back through here.
 */

import { DurableObject } from "cloudflare:workers";

export interface Env {
  BROWSER_HOSTS: DurableObjectNamespace<BrowserHostContainer>;
  /** The API's BROWSER_HOST_KEY (wrangler secret). */
  BROWSER_HOST_KEY: string;
  /** http://[user:password@]host:port the browser goes out through (optional secret). */
  BROWSER_HOST_EGRESS_PROXY?: string;
  /** Fortress's license (optional secret). */
  TILION_LICENSE_KEY?: string;
  BROWSER_HOST_FORTRESS: string;
  FORTRESS_TIMEZONE: string;
  FORTRESS_LANGUAGES: string;
}

const HOST_ROUTE = /^(\/hosts\/[0-9a-f]{32})(\/.*)$/;
/** The host's own port, header names and close code: apps/api/app/constants/browser.py. */
const HOST_PORT = 8930;
const HOST_KEY_HEADER = "X-Host-Key";
const SESSION_GONE_CODE = 4404;

/** Under the 30 s the API waits for an open (host_client.py), so it hears why one failed. */
const READY_WAIT_MS = 25_000;
const READY_POLL_MS = 250;
/** How long a failed call waits to hear that the container has stopped. */
const STOPPED_WAIT_MS = 1_000;
/** How long a container outlives its last request before a lease says otherwise. */
const OPENING_INACTIVITY_MS = 3 * 60_000;
/** Past its lease the host ends the session itself; the container goes a little later. */
const LEASE_GRACE_MS = 60_000;
/** Kept while the session is open, and what says it is: `running` lags a container that just stopped. */
const INACTIVITY_KEY = "inactivityMs";

const refuse = (status: number, detail: string) =>
  Response.json({ detail }, { status });

async function sameKey(given: string | null, key: string): Promise<boolean> {
  if (!given || !key) return false;
  const digest = (text: string) =>
    crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  const [a, b] = await Promise.all([digest(given), digest(key)]);
  return crypto.subtle.timingSafeEqual(a, b);
}

const opensSocket = (request: Request) =>
  request.headers.get("Upgrade")?.toLowerCase() === "websocket";

/** The answer for a session whose container is gone, as the host itself gives it. */
function sessionGone(request: Request): Response {
  if (!opensSocket(request)) return refuse(404, "session not found");
  const { 0: client, 1: server } = new WebSocketPair();
  server.accept();
  server.close(SESSION_GONE_CODE);
  return new Response(null, { status: 101, webSocket: client });
}

export class BrowserHostContainer extends DurableObject<Env> {
  private readonly container: Container;

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    if (!ctx.container) throw new Error("no container is configured");
    this.container = ctx.container;
    if (this.container.running) {
      // A restarted object forgets its timeout, and the container would stop under a paused session.
      void ctx.blockConcurrencyWhile(async () => {
        const kept = await ctx.storage.get<number>(INACTIVITY_KEY);
        await this.container.setInactivityTimeout(
          kept ?? OPENING_INACTIVITY_MS,
        );
      });
    }
  }

  override async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const [, base, path] = HOST_ROUTE.exec(url.pathname) ?? [];
    if (!base || !path) return refuse(404, "no such host");

    if (request.method === "POST" && path === "/sessions") {
      return this.open(request, `${url.origin}${base}`);
    }
    if (!(await this.isOpen())) return sessionGone(request);

    const lease = path.endsWith("/lease")
      ? await request.clone().json<{ seconds: number }>()
      : null;
    let response: Response;
    try {
      response = await this.forward(request, path + url.search);
    } catch (error) {
      console.error("browser container did not answer", error);
      // Still running, it may answer the next call; crashed or evicted, its session is gone for good.
      if (!(await this.hasStopped())) {
        return refuse(503, "browser container did not answer");
      }
      await this.ctx.storage.deleteAll();
      return sessionGone(request);
    }
    if (response.ok && lease) {
      await this.keepFor(lease.seconds * 1000 + LEASE_GRACE_MS);
    }
    if (response.ok && request.method === "DELETE") {
      // Read whole first: the login state it carries dies with the container.
      const state = await response.arrayBuffer();
      await this.stop();
      return new Response(state, response);
    }
    return response;
  }

  private async isOpen(): Promise<boolean> {
    if (!this.container.running) return false;
    return (await this.ctx.storage.get(INACTIVITY_KEY)) !== undefined;
  }

  private hasStopped(): Promise<boolean> {
    const stopped = () => true;
    return Promise.race([
      this.container.monitor().then(stopped, stopped),
      scheduler.wait(STOPPED_WAIT_MS).then(() => false),
    ]);
  }

  /** Start this address's container and open its one session; a failed open leaves nothing running. */
  private async open(request: Request, address: string): Promise<Response> {
    if (this.container.running) return refuse(409, "this host already opened");
    try {
      this.container.start({
        enableInternet: true,
        env: {
          BROWSER_HOST_URL: address,
          BROWSER_HOST_PORT: String(HOST_PORT),
          BROWSER_HOST_MAX_SESSIONS: "1",
          BROWSER_HOST_KEY: this.env.BROWSER_HOST_KEY,
          BROWSER_HOST_EGRESS_PROXY: this.env.BROWSER_HOST_EGRESS_PROXY ?? "",
          BROWSER_HOST_FORTRESS: this.env.BROWSER_HOST_FORTRESS,
          FORTRESS_TIMEZONE: this.env.FORTRESS_TIMEZONE,
          FORTRESS_LANGUAGES: this.env.FORTRESS_LANGUAGES,
          TILION_LICENSE_KEY: this.env.TILION_LICENSE_KEY ?? "",
        },
      });
      await this.keepFor(OPENING_INACTIVITY_MS);
      await this.untilReady();
      const response = await this.forward(request, "/sessions");
      if (!response.ok) await this.stop();
      return response;
    } catch (error) {
      console.error("browser container did not open", error);
      await this.stop();
      return refuse(503, "browser container did not start");
    }
  }

  private forward(request: Request, path: string): Promise<Response> {
    return this.container
      .getTcpPort(HOST_PORT)
      .fetch(new Request(`http://browser-host${path}`, request));
  }

  private async untilReady(): Promise<void> {
    const deadline = Date.now() + READY_WAIT_MS;
    const headers = { [HOST_KEY_HEADER]: this.env.BROWSER_HOST_KEY };
    let last: unknown;
    while (Date.now() < deadline) {
      if (!this.container.running) throw new Error("the container exited");
      try {
        const health = await this.container
          .getTcpPort(HOST_PORT)
          .fetch("http://browser-host/healthz", { headers });
        await health.body?.cancel();
        if (health.ok) return;
        last = `healthz answered ${health.status}`;
      } catch (error) {
        // Nothing listens on the port until the host is up.
        last = error;
      }
      await scheduler.wait(READY_POLL_MS);
    }
    throw new Error(`not ready in ${READY_WAIT_MS} ms`, { cause: last });
  }

  private async keepFor(inactivityMs: number): Promise<void> {
    await this.ctx.storage.put(INACTIVITY_KEY, inactivityMs);
    await this.container.setInactivityTimeout(inactivityMs);
  }

  private async stop(): Promise<void> {
    if (this.container.running) await this.container.destroy();
    await this.ctx.storage.deleteAll();
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const base = HOST_ROUTE.exec(new URL(request.url).pathname)?.[1];
    if (!base) return refuse(404, "no such host");
    // A socket carries its session's own token, which the host checks; all else carries the key.
    if (
      !opensSocket(request) &&
      !(await sameKey(
        request.headers.get(HOST_KEY_HEADER),
        env.BROWSER_HOST_KEY,
      ))
    ) {
      return refuse(401, "missing or invalid host key");
    }
    return env.BROWSER_HOSTS.getByName(base).fetch(request);
  },
};
