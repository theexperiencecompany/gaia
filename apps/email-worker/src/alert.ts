import type { Env } from "./env";
import type { OutboundEmail } from "./message";

/** Tell a person that an email was not sent. Names the recipient's domain, never the address or subject. */
export async function alertUndelivered(
  env: Pick<Env, "SLACK_WEBHOOK_URL">,
  email: OutboundEmail,
  deliveryId: string,
  reason: string,
): Promise<void> {
  const domains = [
    ...new Set(email.to.map((address) => address.split("@").at(-1))),
  ].join(", ");
  const response = await fetch(env.SLACK_WEBHOOK_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text:
        `Email not sent: ${reason}\n` +
        `From ${email.sender} to ${domains}\n` +
        `Send it again: wrangler workflows instances restart gaia-email-delivery ${deliveryId}`,
    }),
  });
  if (!response.ok) throw new Error(`Slack answered ${response.status}`);
}
