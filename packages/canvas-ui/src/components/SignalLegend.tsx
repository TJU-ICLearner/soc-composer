import { useId, useState } from 'react';
import { signalKinds } from '../graph';
import { strings } from '../i18n';
import type { Language, SignalKind } from '../types';
import { signalMarkerProps } from './BusEdge';

interface Props {
  counts: ReadonlyMap<SignalKind, number>;
  language: Language;
  activeFilter: SignalKind | null;
  onFilter: (kind: SignalKind | null) => void;
  markerPrefix: string;
}

export function SignalLegend({ counts, language, activeFilter, onFilter, markerPrefix }: Props) {
  const [expanded, setExpanded] = useState(true);
  const listId = useId();
  const copy = strings(language);

  return (
    <section className="signal-legend" aria-label={copy.signalLegend}>
      <header className="signal-legend-header">
        <h2>{copy.signalLegend}</h2>
        {activeFilter && <button type="button" className="signal-legend-clear" onClick={() => onFilter(null)}>
          {copy.allSignals}
        </button>}
        <button type="button" className="signal-legend-toggle" aria-expanded={expanded} aria-controls={listId}
          aria-label={expanded ? copy.collapse(copy.signalLegend) : copy.expand(copy.signalLegend)}
          onClick={() => setExpanded(!expanded)}>{expanded ? '▾' : '▸'}</button>
      </header>
      <ul id={listId} className="signal-legend-items" hidden={!expanded}>
        {signalKinds.map((kind) => {
          const count = counts.get(kind);
          if (!count) return null;
          return (
            <li key={kind}>
              <button type="button" className={`signal-legend-row signal-${kind}`} aria-pressed={activeFilter === kind}
                aria-label={`${copy.signalLabels[kind]} ${count}`}
                onClick={() => onFilter(activeFilter === kind ? null : kind)}>
                <svg width="34" height="14" viewBox="0 0 34 14" aria-hidden="true">
                  <path className="signal-swatch" d="M1 7H33" strokeDasharray="none" {...signalMarkerProps(kind, markerPrefix)} />
                </svg>
                <span className="signal-legend-label">{copy.signalLabels[kind]}</span>
                <span className="signal-legend-count">{count}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
