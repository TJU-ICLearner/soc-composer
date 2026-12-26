import { useEffect, useId, useRef, useState } from 'react';
import { strings } from '../i18n';
import type { IpSyncDiffPayload, Language } from '../types';

interface Props {
  diff?: IpSyncDiffPayload;
  language: Language;
  pending?: boolean;
  error?: string;
  onApply?: (renames: [string, string][]) => void;
  onClose: () => void;
}

function Changes({ label, kind, entries }: { label: string; kind: string; entries: string[] }) {
  if (!entries.length) return null;
  return <div className="sync-diff-changes" data-kind={kind}>
    <h4>{label}</h4>
    <ul>{entries.map((entry) => <li key={entry}>{entry}</li>)}</ul>
  </div>;
}

export function SyncDiffPanel({ diff, language, pending, error, onApply, onClose }: Props) {
  const copy = strings(language);
  const heading = useId();
  const panel = useRef<HTMLElement>(null);
  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set());
  const renames = diff?.suggestedRenames.map((rename): [string, string] =>
    Array.isArray(rename) ? rename : [rename.oldPort, rename.newPort]) ?? [];
  useEffect(() => {
    const opener = document.activeElement;
    panel.current?.focus();
    return () => { if (opener instanceof HTMLElement) opener.focus(); };
  }, []);
  return <section ref={panel} tabIndex={-1} role="dialog" aria-labelledby={heading} aria-busy={Boolean(pending)}
    className="mapping-popover sync-diff-panel nodrag nopan" onKeyDown={(event) => {
      if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
    }}>
    <header><h2 id={heading}>{copy.syncDiffTitle}</h2>
      <button type="button" className="popover-close" aria-label={copy.close} onClick={onClose}>×</button>
    </header>
    <div className="sync-diff-body">
      {!diff && pending && <p role="status">{copy.loadingSyncDiff}</p>}
      {diff && !diff.hasChanges && <p role="status">{copy.noSyncChanges}</p>}
      {diff?.diagnostics?.map((message) => <p key={message} className="mapping-error">{message}</p>)}
      {diff?.hasChanges && <>
        {diff.modules.map(({ module, addedPorts, removedPorts, widthChangedPorts, directionChangedPorts }) =>
          <section className="sync-diff-module" key={module}>
          <h3>{module}</h3>
          <Changes kind="added" label={copy.syncAdded} entries={addedPorts.map(({ portName }) => portName)} />
          <Changes kind="removed" label={copy.syncRemoved} entries={removedPorts.map(({ portName }) => portName)} />
          <Changes kind="width" label={copy.syncWidth} entries={widthChangedPorts.map(({ portName, oldWidth, newWidth, oldRange, newRange }) =>
            `${portName} · ${oldRange || (oldWidth ?? '?')} → ${newRange || (newWidth ?? '?')}`)} />
          <Changes kind="width" label={copy.syncDirection} entries={(directionChangedPorts ?? []).map(({ portName, oldDirection, newDirection }) =>
            `${portName} · ${oldDirection} → ${newDirection}`)} />
        </section>)}
        <section className="sync-diff-nets">
          <h3>{copy.syncAffected} ({diff.affectedConnections.length})</h3>
          <ul>{diff.affectedConnections.map(({ source, destination, netName, connId, reason }) =>
            <li key={JSON.stringify([source, destination, connId, reason])}>
              {netName && <strong>{netName} · </strong>}{source} → {destination}
            </li>)}</ul>
        </section>
        {renames.length > 0 && <fieldset>
          <legend>{copy.syncRenames}</legend>
          {renames.map((pair) => {
            const key = JSON.stringify(pair);
            return <label key={key}><input type="checkbox" checked={checked.has(key)} disabled={pending || !onApply}
              onChange={(event) => {
                const selected = event.currentTarget.checked;
                setChecked((previous) => {
                  const next = new Set(previous);
                  if (selected) next.add(key);
                  else next.delete(key);
                  return next;
                });
              }} />{pair[0]} → {pair[1]}</label>;
          })}
        </fieldset>}
      </>}
    </div>
    {error && <p role="alert" className="mapping-error">{error}</p>}
    {onApply && diff?.hasChanges && <button type="button" className="mapping-apply" disabled={pending}
      onClick={() => onApply(renames.filter((pair) => checked.has(JSON.stringify(pair))))}>{copy.applySync}</button>}
  </section>;
}
