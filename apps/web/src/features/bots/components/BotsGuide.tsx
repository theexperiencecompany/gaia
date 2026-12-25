import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";
import FAQAccordion from "@/components/seo/FAQAccordion";
import InlineCode from "@/components/ui/InlineCode";
import { isSelfhostWeb } from "@/lib/selfhost";
import { BOT_COMMAND_GROUPS, BOTS_FAQS } from "../pageContent";

function GuideSection({
  title,
  children,
}: Readonly<{
  title: string;
  children: ReactNode;
}>) {
  return (
    <section
      className={surfaceVariants({
        tone: "panel",
        pad: "none",
        className: "rounded-[2.75rem] p-6 sm:p-10",
      })}
    >
      <h2 className="title-part mb-4">{title}</h2>
      {children}
    </section>
  );
}

/** How linking works, the everyday commands and the FAQ, below the bot cards. */
export default function BotsGuide() {
  return (
    <>
      <div className="grid gap-4 lg:grid-cols-[1fr_1.25fr]">
        <GuideSection title="Link your account">
          <p className="leading-relaxed text-ink-muted">
            Send <InlineCode>/auth</InlineCode> in a chat with GAIA. It replies
            with a one-time link that expires in 10 minutes. Open it, sign in,
            and that chat is connected to your GAIA account. Send{" "}
            <InlineCode>/unlink</InlineCode> to disconnect.
            {!isSelfhostWeb() && " Chatting through the bots needs GAIA Pro."}
          </p>
        </GuideSection>

        <GuideSection title="Commands">
          <dl className="divide-y divide-line">
            {BOT_COMMAND_GROUPS.map((group) => (
              <div
                key={group.description}
                className="grid gap-2 py-3 sm:grid-cols-[180px_1fr] sm:gap-6"
              >
                <dt className="flex flex-wrap gap-2">
                  {group.commands.map((command) => (
                    <InlineCode key={command}>{command}</InlineCode>
                  ))}
                </dt>
                <dd className="text-ink-body">{group.description}</dd>
              </div>
            ))}
          </dl>
        </GuideSection>
      </div>

      <section className="mx-auto mt-24 w-full max-w-3xl px-3">
        <h2 className="title-section mb-8 text-center">Questions</h2>
        <FAQAccordion faqs={BOTS_FAQS} />
      </section>
    </>
  );
}
