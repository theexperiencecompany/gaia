/**
 * Rule: a live stream that keeps failing waits longer after each failure, never
 * past STREAM_RECONNECT.maxTimeout, and a refusal that fails the same way every
 * time (a 4xx other than 408 and 429) is never retried.
 *
 * Covers libs/shared/ts/src/retry.ts (reconnectDelayMs, isRetryableStatus) as
 * conversation/follow.ts's loop uses them: each failed connection waits
 * reconnectDelayMs(attempt) and counts one more failure, a connection that
 * delivered a frame resets the count, and a status isRetryableStatus refuses
 * stops the loop. A wait that shrank or ran unbounded would hammer the API
 * after an outage or leave the chat dark for minutes.
 *
 * Bounds: up to twelve consecutive failures, which runs well past the cap; the
 * statuses are the ones the API answers a stream with.
 */
import {
  isRetryableStatus,
  RETRY_POLICY,
  reconnectDelayMs,
} from "../../../libs/shared/ts/src/retry";

const MAX_FAILURES = 12;

let attempt = 0;
let lastWait = 0;
let previousWait = 0;
let stopped = false;
let retriedRefusal = false;

/** A connection failed with a status (or with none: a network drop). */
export const fail = (status: 0 | 401 | 403 | 404 | 408 | 429 | 500 | 503) => {
  if (stopped || attempt >= MAX_FAILURES) return;
  if (status !== 0 && !isRetryableStatus(status)) {
    stopped = true;
    return;
  }
  if (status >= 400 && status < 500 && status !== 408 && status !== 429)
    retriedRefusal = true;
  previousWait = lastWait;
  lastWait = reconnectDelayMs(attempt);
  attempt += 1;
};

/** A connection delivered a frame: the next failure starts the backoff over. */
export const deliver = () => {
  if (stopped || attempt === 0) return;
  attempt = 0;
  lastWait = 0;
  previousWait = 0;
};

export const waitsGrowAndStayCapped = () =>
  lastWait >= previousWait &&
  lastWait <= RETRY_POLICY.STREAM_RECONNECT.maxTimeout &&
  (attempt === 0 || lastWait >= RETRY_POLICY.STREAM_RECONNECT.minTimeout);

export const neverRetriesARefusal = () => !retriedRefusal;
