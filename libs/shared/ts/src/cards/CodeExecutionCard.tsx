import { Accordion, accordionVariants, Box, CodeBlock } from "@card-kit";
import type { ReactNode } from "react";
import type { CodeData } from "../chat";
import { CodeCharts } from "./CodeCharts";
import { CodeExecutionOutput } from "./CodeExecutionOutput";

const accordionStyles = accordionVariants({ variant: "shadow" });
const TRIGGER_CLASS = "text-sm font-medium text-gray-300 hover:text-white";
// v2 sized this chevron to the trigger's 14px text, not its heading's 24px
const INDICATOR_CLASS = accordionStyles.indicator({ className: "size-[1em]" });

interface SectionProps {
  id: string;
  title: string;
  children: ReactNode;
}

function Section({ id, title, children }: SectionProps) {
  return (
    <Accordion.Item id={id}>
      <Accordion.Heading>
        <Accordion.Trigger
          className={`${accordionStyles.trigger()} ${TRIGGER_CLASS}`}
        >
          {title}
          <Accordion.Indicator className={INDICATOR_CLASS} />
        </Accordion.Trigger>
      </Accordion.Heading>
      <Accordion.Panel>
        <Box className="pb-2">{children}</Box>
      </Accordion.Panel>
    </Accordion.Item>
  );
}

export function CodeExecutionCard({ code_data }: { code_data: CodeData }) {
  const { code, language, output, status, charts } = code_data;
  return (
    <Box className="w-full rounded-3xl rounded-l-none bg-zinc-800 px-3 py-4 sm:max-w-[30vw]">
      <Accordion
        allowsMultipleExpanded
        defaultExpandedKeys={["output", "charts"]}
        className={accordionStyles.base({ className: "w-full" })}
      >
        <Section id="code" title="Executed Code">
          <Box className="w-full overflow-hidden rounded-[15px] rounded-b-[20px] sm:max-w-[30vw]">
            <CodeBlock code={code} language={language} />
          </Box>
        </Section>
        <Section id="output" title="Output">
          <CodeExecutionOutput
            output={output}
            status={status}
            language={language}
          />
        </Section>
        {charts && charts.length > 0 ? (
          <Section id="charts" title="Charts">
            <CodeCharts charts={charts} />
          </Section>
        ) : null}
      </Accordion>
    </Box>
  );
}
