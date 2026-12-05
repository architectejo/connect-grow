import type { ReactNode, Ref } from "react";
import { cn } from "@/lib/utils";

interface PageHeaderProps {
  /** Petit libellé au-dessus du titre (rubrique). */
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  /** Boutons alignés à droite sur desktop, sous le titre sur mobile. */
  actions?: ReactNode;
  className?: string;
  /** Donne accès au `h1`, rendu alors focalisable par programme (`tabIndex={-1}`). */
  titleRef?: Ref<HTMLHeadingElement>;
}

export function PageHeader({ eyebrow, title, description, actions, className, titleRef }: PageHeaderProps) {
  return (
    <header className={cn("mb-6 flex flex-col gap-4 md:mb-8 md:flex-row md:items-end md:justify-between", className)}>
      <div className="min-w-0 space-y-1.5">
        {eyebrow && <p className="text-xs font-bold uppercase tracking-[0.14em] text-primary">{eyebrow}</p>}
        <h1 ref={titleRef} tabIndex={titleRef ? -1 : undefined} className={cn("text-balance text-2xl font-extrabold text-foreground md:text-3xl", titleRef && "outline-none")}>
          {title}
        </h1>
        {description && <p className="max-w-2xl text-sm text-muted-foreground md:text-base">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap gap-2">{actions}</div>}
    </header>
  );
}
