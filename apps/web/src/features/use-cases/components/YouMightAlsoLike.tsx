import type { TaskTemplateResponse } from "@shared/api/generated";

import TemplateCard from "@/features/use-cases/components/TemplateCard";

interface YouMightAlsoLikeProps {
  /** Server-picked by relatedUseCases, so the links are in the SSR HTML. */
  readonly templates: readonly TaskTemplateResponse[];
}

export function YouMightAlsoLike({ templates }: YouMightAlsoLikeProps) {
  if (templates.length === 0) return null;

  return (
    <div className="mx-auto max-w-5xl">
      <div className="my-20 border border-t border-zinc-900" />
      <div className="mx-auto space-y-6">
        <h2 className="mx-auto text-center font-serif text-6xl font-normal text-foreground">
          You might also like
        </h2>
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {templates.map((template) => (
            <TemplateCard key={template.id} template={template} />
          ))}
        </div>
      </div>
    </div>
  );
}
