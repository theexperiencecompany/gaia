"use client";

import { Accordion } from "@heroui/react";
import { accordionVariants } from "@shared/cards/accordionVariants";
import { toneVariants } from "@shared/cards/tone";
import { PageGaia } from "@/components/shared/PageGaia";
import type { FAQItem } from "@/lib/faq";

const accordionStyles = accordionVariants();

interface FAQPageClientProps {
  faqs: FAQItem[];
}

export default function FAQPageClient({ faqs }: Readonly<FAQPageClientProps>) {
  return (
    <div className="flex min-h-screen w-screen justify-center px-6 pt-36 pb-28">
      <div className="w-full max-w-4xl">
        <div className="mb-14 text-center">
          <PageGaia pose="glasses" />
          <h1 className="title-page">Frequently Asked Questions</h1>
          <p className="mt-4 text-xl text-ink-muted">
            Everything you need to know about GAIA and how it works.
          </p>
        </div>

        <h2 className="sr-only">Frequently asked questions</h2>
        <Accordion
          variant="default"
          className="cursor-pointer"
          defaultExpandedKeys={faqs[0] ? [faqs[0].question] : []}
        >
          {faqs.map((item) => (
            <Accordion.Item key={item.question} id={item.question}>
              <Accordion.Heading className="font-normal">
                <Accordion.Trigger
                  className={accordionStyles.trigger({
                    className: "cursor-pointer text-2xl font-normal",
                  })}
                >
                  {item.question}
                  <Accordion.Indicator
                    className={accordionStyles.indicator()}
                  />
                </Accordion.Trigger>
              </Accordion.Heading>
              <Accordion.Panel>
                <div
                  className={toneVariants({
                    tone: "muted",
                    className: accordionStyles.content({
                      className: "mb-6 max-w-[90%] text-xl font-light",
                    }),
                  })}
                >
                  <span className="select-text">{item.answer}</span>
                </div>
              </Accordion.Panel>
            </Accordion.Item>
          ))}
        </Accordion>
      </div>
    </div>
  );
}
