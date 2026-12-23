import Link from "next/link";

export interface AutomateCombo {
  slug: string;
  toolA: string;
  toolB: string;
  tagline: string;
}

interface IntegrationAutomateGuidesProps {
  combos: AutomateCombo[];
}

export function IntegrationAutomateGuides({
  combos,
}: IntegrationAutomateGuidesProps) {
  return (
    <section className="space-y-6 rounded-3xl bg-glass p-8 backdrop-blur-md">
      <div>
        <h2 className="mb-2 text-2xl font-medium text-foreground">
          Automate this integration with other tools
        </h2>
        <p className="text-sm leading-relaxed text-ink-muted">
          Step-by-step guides for connecting it to the tools you already use.
        </p>
      </div>
      <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
        {combos.map((combo) => (
          <Link
            key={combo.slug}
            href={`/automate/${combo.slug}`}
            className="group rounded-3xl bg-raised p-4 transition-colors select-none hover:bg-card-hover"
          >
            <h3 className="mb-1 text-base font-medium text-ink group-hover:text-accent">
              {combo.toolA} + {combo.toolB}
            </h3>
            <p className="line-clamp-2 text-sm leading-relaxed text-ink-muted">
              {combo.tagline}
            </p>
          </Link>
        ))}
      </div>
    </section>
  );
}
