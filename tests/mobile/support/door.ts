import {
  createServer,
  type IncomingMessage,
  request,
  type Server,
  type ServerResponse,
} from "node:http";
import type { Socket } from "node:net";
import { API_ORIGIN } from "./fixtures";

/** The API behind a door the test can shut, or hold answers back at: a phone's bad connection. */
export class Door {
  private readonly sockets = new Set<Socket>();
  private readonly waiting: (() => void)[] = [];
  private server: Server | null = null;
  private port = 0;
  private holds: ((path: string) => boolean) | null = null;

  get origin(): string {
    return `http://localhost:${this.port}`;
  }

  /** How many answers wait to be let through. */
  get held(): number {
    return this.waiting.length;
  }

  async unlock(): Promise<void> {
    const server = createServer((asked, answer) => this.pass(asked, answer));
    server.on("connection", (socket) => {
      this.sockets.add(socket);
      socket.on("close", () => this.sockets.delete(socket));
    });
    await new Promise<void>((resolve) => server.listen(this.port, resolve));
    const address = server.address();
    if (address === null || typeof address === "string")
      throw new Error("the door listens on no port");
    this.port = address.port;
    this.server = server;
  }

  /** Keep back the answers to paths that match, though the API has given them, until release. */
  hold(matches: (path: string) => boolean): void {
    this.holds = matches;
  }

  release(): void {
    this.holds = null;
    for (const letThrough of this.waiting.splice(0)) letThrough();
  }

  async shut(): Promise<void> {
    const { server } = this;
    if (!server) return;
    this.server = null;
    this.release();
    const closed = new Promise((resolve) => server.close(resolve));
    for (const socket of this.sockets) socket.destroy();
    await closed;
  }

  private pass(asked: IncomingMessage, answer: ServerResponse): void {
    const path = asked.url ?? "/";
    const isHeld = this.holds?.(path) ?? false;
    const upstream = request(
      new URL(path, API_ORIGIN),
      { method: asked.method, headers: asked.headers },
      (given) => {
        const give = () => {
          answer.writeHead(given.statusCode ?? 502, given.headers);
          given.pipe(answer);
        };
        if (isHeld) this.waiting.push(give);
        else give();
      },
    );
    upstream.on("error", () => answer.destroy());
    answer.on("close", () => upstream.destroy());
    asked.pipe(upstream);
  }
}
