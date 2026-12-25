import { useLayoutEffect, useRef } from 'react';
import { strings } from '../i18n';
import type { HierarchyContext, Language } from '../types';

interface Props {
  context: HierarchyContext;
  language: Language;
  onNavigate: (depth: number) => void;
  onPromote: () => void;
}

export function BreadcrumbBar({ context, language, onNavigate, onPromote }: Props) {
  const { mode, breadcrumb, canPromoteEditable } = context;
  const current = breadcrumb.length - 1;
  const copy = strings(language);
  const trail = useRef<HTMLOListElement>(null);
  useLayoutEffect(() => {
    if (trail.current) trail.current.scrollLeft = trail.current.scrollWidth;
  }, [current, language]);
  if (current < 1) return null;

  return (
    <nav className="breadcrumb-bar" aria-label={copy.hierarchy}>
      <button type="button" className="breadcrumb-back" onClick={() => onNavigate(current - 1)}>{copy.back}</button>
      <ol className="breadcrumb-trail" ref={trail}>
        {breadcrumb.map(({ instance, module }, index) => {
          const label = index === 0 || !instance || instance === module ? module : `${instance} (${module})`;
          return (
            <li key={index}>
              {index > 0 && <span className="breadcrumb-divider" aria-hidden="true">›</span>}
              {index === current ? <span aria-current="location" title={label}>{label}</span>
                : <button type="button" title={label} onClick={() => onNavigate(index)}>{label}</button>}
            </li>
          );
        })}
      </ol>
      <div className="breadcrumb-actions">
        <span className="hierarchy-mode" data-mode={mode}>{mode === 'readonly_rtl' ? copy.readOnly : copy.editableSubCanvas}</span>
        {mode === 'readonly_rtl' && canPromoteEditable && <button type="button" className="breadcrumb-promote" onClick={onPromote}>
          {copy.makeEditable}
        </button>}
      </div>
    </nav>
  );
}
