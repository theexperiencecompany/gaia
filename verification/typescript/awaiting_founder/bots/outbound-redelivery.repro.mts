// Repro (bots_shared.outbound_at_most_once): a queued message the broker redelivers after it was
// already sent is sent again. Real OutboundConsumer; only amqplib (the broker) and the platform
// are stubbed. The broker redelivers an unacked message when the consumer dies, or its ack is
// lost, after the send and before the ack: here the same envelope arrives twice, as redelivered.
// Run from verification/typescript on the M4: node --import tsx ./awaiting_founder/bots/outbound-redelivery.repro.mts
import { createRequire } from "node:module";

const channel = {
  assertExchange: async () => undefined, assertQueue: async () => undefined, bindQueue: async () => undefined,
  prefetch: async () => undefined, ack: () => undefined, nack: () => undefined,
  handler: null as null | ((msg: unknown) => void),
  consume: async (_queue: string, handler: (msg: unknown) => void) => { channel.handler = handler; },
};
const connection = { on: () => undefined, createChannel: async () => channel, close: async () => undefined };
const consumerFile = new URL("../../../../libs/shared/ts/src/bots/consumer/outbound-consumer.ts", import.meta.url);
createRequire(consumerFile)("amqplib").connect = async () => connection;

const { OutboundConsumer } = await import("../../../../libs/shared/ts/src/bots/consumer/outbound-consumer.ts");

const sent: string[] = [];
const consumer = new OutboundConsumer(
  "telegram", "amqp://test",
  async (_destination: string, text: string) => { sent.push(text); },
  async () => undefined, async () => undefined, "https://api.gaia.test", () => undefined,
);
await consumer.start();

const envelope = { id: "env-1", platform: "telegram", destination_id: "1555", text: "Your 9am reminder", enqueued_at: "2026-01-01T00:00:00Z" };
const message = (redelivered: boolean) => ({ content: Buffer.from(JSON.stringify(envelope)), fields: { redelivered } });
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

channel.handler?.(message(false));
await settle();
channel.handler?.(message(true));
await settle();
console.log(`platform sends for one envelope: ${JSON.stringify(sent)}`);
console.log(sent.length === 2 ? "REPRODUCED: the redelivered envelope was sent a second time" : "not reproduced");
process.exit(0);
