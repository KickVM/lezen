import type { ReactNode } from "react";

/** Paginakop: titel en beschrijving links, acties rechts, daaronder optioneel navigatie. */
export function PageHeader({
  title,
  description,
  lead,
  actions,
  className,
}: {
  title: string;
  className?: string;
  description?: string;
  lead?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className={className ? `page-header ${className}` : "page-header"}>
      <div className="page-header-row">
        <div className="page-header-text">
          <h1>{title}</h1>
          {description && <p>{description}</p>}
        </div>
        {actions && <div className="page-header-actions">{actions}</div>}
      </div>
      {lead}
    </header>
  );
}
