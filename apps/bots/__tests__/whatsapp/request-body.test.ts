/**
 * Tests for the bounded webhook body reader (memory-exhaustion DoS guard).
 *
 * Covered behaviors of readBodyBytesBounded:
 * 1.  Returns the bytes of a body under the cap
 * 2.  Accepts a body whose size is exactly the cap
 * 3.  Returns BODY_TOO_LARGE for a body one byte over the cap
 * 4.  Returns BODY_TOO_LARGE when the overflow spans multiple chunks, and
 *     cancels the stream instead of buffering the rest
 * 5.  Concatenates multiple chunks in order
 * 6.  Returns the bytes exactly as received (the HMAC is computed over them)
 * 7.  Returns no bytes when there is no body
 * 8.  Returns BODY_READ_TIMEOUT when a stalled stream blows the read deadline
 */

import {
  BODY_READ_TIMEOUT,
  BODY_TOO_LARGE,
  readBodyBytesBounded,
} from "@gaia/shared/bots";
import { describe, expect, it, vi } from "vitest";

const enc = new TextEncoder();

/** Build a minimal Request-like object streaming the given byte chunks. */
function requestOf(...chunks: Uint8Array[]): Request {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      controller.close();
    },
  });
  return { body: stream } as unknown as Request;
}

describe("readBodyBytesBounded", () => {
  it("returns the bytes of a body under the cap", async () => {
    const result = await readBodyBytesBounded(
      requestOf(enc.encode("hello")),
      100,
    );
    expect(result).toEqual(enc.encode("hello"));
  });

  it("accepts a body exactly at the cap", async () => {
    const body = "0123456789"; // 10 bytes
    const result = await readBodyBytesBounded(requestOf(enc.encode(body)), 10);
    expect(result).toEqual(enc.encode(body));
  });

  it("rejects a body one byte over the cap", async () => {
    const result = await readBodyBytesBounded(
      requestOf(enc.encode("01234567890")),
      10,
    );
    expect(result).toBe(BODY_TOO_LARGE);
  });

  it("rejects and cancels the stream when overflow spans multiple chunks", async () => {
    const cancel = vi.fn();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(enc.encode("aaaaaa")); // 6 bytes (under cap)
        controller.enqueue(enc.encode("bbbbbb")); // +6 = 12 (over cap 10)
        controller.enqueue(enc.encode("cccccc")); // must never be read
      },
      cancel,
    });
    const request = { body: stream } as unknown as Request;

    const result = await readBodyBytesBounded(request, 10);

    expect(result).toBe(BODY_TOO_LARGE);
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("concatenates multiple chunks in order", async () => {
    const result = await readBodyBytesBounded(
      requestOf(enc.encode("ab"), enc.encode("cd"), enc.encode("ef")),
      100,
    );
    expect(result).toEqual(enc.encode("abcdef"));
  });

  it("returns bytes that are not valid UTF-8 untouched", async () => {
    const bytes = new Uint8Array([0xef, 0xbb, 0xbf, 0x7b, 0x7d, 0xff]);

    const result = await readBodyBytesBounded(
      requestOf(bytes.slice(0, 2), bytes.slice(2)),
      100,
    );

    expect(result).toEqual(bytes);
  });

  it("returns no bytes when there is no body", async () => {
    const result = await readBodyBytesBounded(
      { body: null } as unknown as Request,
      100,
    );
    expect(result).toEqual(new Uint8Array(0));
  });

  it("returns BODY_READ_TIMEOUT when the stream stalls past the deadline", async () => {
    // A source-less stream never enqueues or closes: read() would block
    // forever. The deadline must cancel the reader and unblock the loop.
    const stream = new ReadableStream<Uint8Array>();
    const request = { body: stream } as unknown as Request;

    const result = await readBodyBytesBounded(request, 1000, 50);

    expect(result).toBe(BODY_READ_TIMEOUT);
  });
});
