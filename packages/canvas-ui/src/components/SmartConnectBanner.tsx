import { useId } from 'react';
import { strings } from '../i18n';
import type { Language, SmartConnectMismatch } from '../types';

export function SmartConnectBanner({ applied, widthMismatches, language, onClose, onMapWidth }: {
  applied: number;
  widthMismatches: SmartConnectMismatch[];
  language: Language;
  onClose: () => void;
  onMapWidth: (mismatch: SmartConnectMismatch, screenX: number, screenY: number) => void;
}) {
  const copy = strings(language);
  const titleId = useId();
  if (!widthMismatches.length) return null;

  return (
    <section className="smart-connect-banner" aria-labelledby={titleId}>
      <header>
        <h2 id={titleId}>{copy.smartConnectMismatches(applied, widthMismatches.length)}</h2>
        <button type="button" className="popover-close" onClick={onClose} aria-label={copy.close}>×</button>
      </header>
      <ul>
        {widthMismatches.map((mismatch) => (
          <li key={JSON.stringify([mismatch.source, mismatch.target])}>
            <span className="smart-connect-pair" title={mismatch.reason}>
              {mismatch.source} <span>({mismatch.sourceWidth}b)</span> → {mismatch.target} <span>({mismatch.targetWidth}b)</span>
            </span>
            <button type="button" className="map-width" onClick={(event) => {
              const bounds = event.currentTarget.getBoundingClientRect();
              const x = event.clientX || bounds.left + bounds.width / 2;
              const y = event.clientY || bounds.top + bounds.height / 2;
              onMapWidth(mismatch, x, y);
            }}>{copy.mapWidth}</button>
          </li>
        ))}
      </ul>
    </section>
  );
}
