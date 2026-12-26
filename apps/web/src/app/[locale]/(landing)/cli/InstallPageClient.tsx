"use client";

import { Tabs, Tooltip } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { CLI_INSTALL_COMMANDS } from "@shared/cli/command-manifest";
import Image from "next/image";
import Link from "next/link";
import { type ReactNode, useState } from "react";
import { Press } from "@/components/card-kit/press";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { LinkButton } from "@/components/shared/LinkButton";
import { PageGaia } from "@/components/shared/PageGaia";
import { tabsVariants } from "@/components/shared/tabsVariants";
import CopyButton from "@/components/ui/CopyButton";
import InlineCode from "@/components/ui/InlineCode";
import SectionHeader from "@/features/landing/components/demo/founders-demo/SectionHeader";
import NumberedSteps from "@/features/landing/components/shared/NumberedSteps";
import {
  CLI_FAQS,
  CLI_REFERENCE_URL,
  INSTALLER_COMMAND,
  SELFHOST_DOCS_URL,
  SELFHOST_REQUIREMENTS,
  SELFHOST_SETUP_URL,
} from "@/features/landing/data/cliContent";
import { copyText } from "@/lib/clipboard";
import { siteConfig } from "@/lib/seo";

function CodeBlock({ code }: Readonly<{ code: string }>) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await copyText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      console.error("Failed to copy text:", err);
    }
  };

  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        pad: "none",
        className:
          "rounded-4xl relative flex items-center gap-2 p-1 px-4 hover:bg-tint transition-colors",
      })}
    >
      <Tooltip closeDelay={0}>
        <Tooltip.Trigger className="min-w-0 flex-1">
          <Press
            onPress={handleCopy}
            className="w-full cursor-pointer text-left"
          >
            <code className="text-sm break-words text-accent max-sm:text-xs">
              {code}
            </code>
          </Press>
        </Tooltip.Trigger>
        <Tooltip.Content>
          {copied ? "Copied!" : "Click to copy"}
        </Tooltip.Content>
      </Tooltip>
      <CopyButton textToCopy={code} copied={copied} onCopy={handleCopy} />
    </div>
  );
}

function InstallTab({
  code,
  hint,
}: Readonly<{ code: string; hint: ReactNode }>) {
  return (
    <div className="flex flex-col space-y-3 py-1">
      <CodeBlock code={code} />
      <p className="text-sm text-ink-muted">{hint}</p>
    </div>
  );
}

const packageManagerHint = (
  <>
    Then run <InlineCode>gaia up</InlineCode> to download GAIA and start it.
  </>
);

const installMethods = [
  {
    key: "installer",
    title: "Installer",
    code: INSTALLER_COMMAND,
    hint: (
      <>
        Installs the GAIA CLI, then offers to run{" "}
        <InlineCode>gaia up</InlineCode>: it installs Docker if it&apos;s
        missing, downloads GAIA and starts it.
      </>
    ),
  },
  {
    key: "npm",
    title: "npm",
    code: CLI_INSTALL_COMMANDS.npm,
    hint: packageManagerHint,
  },
  {
    key: "pnpm",
    title: "pnpm",
    code: CLI_INSTALL_COMMANDS.pnpm,
    hint: packageManagerHint,
  },
  {
    key: "bun",
    title: "bun",
    code: CLI_INSTALL_COMMANDS.bun,
    hint: packageManagerHint,
  },
];

const installTabsStyles = tabsVariants({
  variant: "underlined",
  color: "accent",
});

function InstallMethodTabs() {
  return (
    <Tabs className={installTabsStyles.base()}>
      <Tabs.List
        aria-label="Install methods"
        className={installTabsStyles.tabList()}
      >
        {installMethods.map((method) => (
          <Tabs.Tab
            key={method.key}
            id={method.key}
            className={installTabsStyles.tab()}
          >
            {method.title}
            <Tabs.Indicator className={installTabsStyles.tabIndicator()} />
          </Tabs.Tab>
        ))}
      </Tabs.List>
      {installMethods.map((method) => (
        <Tabs.Panel
          key={method.key}
          id={method.key}
          className={installTabsStyles.tabPanel()}
        >
          <InstallTab code={method.code} hint={method.hint} />
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}

const steps = [
  {
    name: "Check what you need",
    body: (
      <ul className="mt-2 space-y-2">
        {SELFHOST_REQUIREMENTS.map((requirement) => (
          <li key={requirement.label}>
            <span className="text-ink">{requirement.label}.</span>{" "}
            {requirement.detail}
          </li>
        ))}
      </ul>
    ),
  },
  {
    name: "Run one command",
    body: (
      <div className="mt-2">
        <InstallMethodTabs />
      </div>
    ),
  },
  {
    name: "Open GAIA and finish setup",
    body: (
      <div className="space-y-3">
        <p>
          GAIA downloads into <InlineCode>~/gaia</InlineCode> and runs in
          Docker. Open <InlineCode>{SELFHOST_SETUP_URL}</InlineCode>, create the
          admin account and pick your AI provider. Invite others by link from
          the Members page in Settings.
        </p>
        <p>
          Keep it running with <InlineCode>gaia update</InlineCode>,{" "}
          <InlineCode>gaia backup</InlineCode> and{" "}
          <InlineCode>gaia doctor</InlineCode>. Every command is in the{" "}
          <Link
            href={CLI_REFERENCE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="text-ink underline underline-offset-4 hover:text-ink-strong"
          >
            CLI reference
          </Link>
          .
        </p>
      </div>
    ),
  },
];

export function InstallPageClient() {
  return (
    <div className="relative flex min-h-screen w-full flex-col items-center">
      <section className="flex w-full max-w-5xl flex-col items-center gap-4 px-6 pt-32">
        <PageGaia pose="coder" />
        <h1 className="title-page max-w-2xl text-center">
          Your own GAIA, on your own machine
        </h1>
        <p className="max-w-xl text-center text-lg text-ink-muted">
          One command sets it up. Your data stays in Docker volumes on your
          machine, and your AI keys stay yours.
        </p>
      </section>

      <div className="mx-auto mt-14 w-full max-w-5xl px-4 sm:px-6">
        <div className="relative aspect-video w-full overflow-hidden rounded-5xl bg-panel">
          <Image
            src="/images/readme/self-host-installer.jpg"
            alt="The GAIA installer: Node.js, the GAIA CLI and Docker installed, then GAIA downloading with a progress bar and a row per service"
            width={2400}
            height={1350}
            priority
            sizes="(min-width: 1024px) 976px, 100vw"
            className="h-full w-full object-cover"
          />
        </div>
      </div>

      <section className="relative z-10 w-full max-w-3xl px-6 pt-20">
        <SectionHeader
          label="Self-hosting"
          headline="Three steps to a running GAIA"
          description="From a fresh machine to your assistant in the browser."
        />
        <NumberedSteps steps={steps} />
      </section>

      <section className="relative z-10 w-full max-w-3xl px-6 pt-20">
        <h2 className="title-section mb-8 text-center">Questions, answered</h2>
        <FAQAccordion faqs={CLI_FAQS} />
      </section>

      <div className="relative z-10 flex flex-wrap justify-center gap-4 px-6 pb-24 pt-12">
        <LinkButton
          href={SELFHOST_DOCS_URL}
          target="_blank"
          rel="noopener noreferrer"
          variant="primary"
        >
          Read the self-hosting guide
        </LinkButton>
        <LinkButton
          href={siteConfig.links.repo}
          target="_blank"
          rel="noopener noreferrer"
          variant="default-soft"
        >
          View on GitHub
        </LinkButton>
        <LinkButton href="/open-source-ai-assistant" variant="ghost">
          Why self-host GAIA
        </LinkButton>
      </div>
    </div>
  );
}
