import { useId, useState, type FormEvent } from 'react';
import { strings } from '../i18n';
import type { Language } from '../types';

interface Props {
  open: boolean;
  language: Language;
  targetEndpoint: string;
  targetWidth: number;
  initialSources?: string[];
  pending?: boolean;
  error?: string;
  candidateDrivers: { endpoint: string; label: string; width: number }[];
  onApply: (target: string, sourcesMsbToLsb: string[]) => void;
  onClose: () => void;
}

const labels = {
  en: { title: 'Concatenate Signals', source: 'Source Signal', choose: 'Choose a source', add: 'Add',
    order: 'MSB → LSB', bits: 'bits', up: 'Move Up', down: 'Move Down', remove: 'Remove',
    preview: 'Verilog Preview', apply: 'Apply', clear: 'Clear Concat' },
  zh: { title: '信号拼接', source: '源信号', choose: '选择源信号', add: '添加',
    order: '最高位 → 最低位', bits: '位', up: '上移', down: '下移', remove: '移除',
    preview: 'Verilog 预览', apply: '应用', clear: '清除拼接' },
};

export function GlueConcatDialog({ open, ...props }: Props) {
  return open ? <ConcatBuilder key={props.targetEndpoint} {...props} /> : null;
}

function ConcatBuilder({ language, targetEndpoint, targetWidth, candidateDrivers, initialSources, pending, error,
  onApply, onClose }: Omit<Props, 'open'>) {
  const copy = labels[language];
  const titleId = useId();
  const [choice, setChoice] = useState('');
  const [order, setOrder] = useState<string[]>(() => [...(initialSources ?? [])]);
  const drivers = new Map(candidateDrivers
    .filter(({ endpoint, width }) => endpoint && endpoint !== targetEndpoint && Number.isInteger(width) && width > 0)
    .map((driver) => [driver.endpoint, driver]));
  const available = [...drivers.values()].filter(({ endpoint }) => !order.includes(endpoint));
  const chosen = available.find(({ endpoint }) => endpoint === choice);
  const width = order.reduce((total, endpoint) => total + (drivers.get(endpoint)?.width ?? 0), 0);
  const valid = order.length > 0 && order.every((endpoint) => drivers.has(endpoint)) && width === targetWidth;

  function move(index: number, step: number) {
    setOrder((previous) => {
      const nextIndex = index + step;
      if (nextIndex < 0 || nextIndex >= previous.length) return previous;
      const updated = [...previous];
      [updated[index], updated[nextIndex]] = [updated[nextIndex], updated[index]];
      return updated;
    });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (valid) onApply(targetEndpoint, [...order]);
  }

  return (
    <form role="dialog" aria-labelledby={titleId} className="mapping-popover glue-concat-dialog nodrag nopan"
      style={{ left: '50%', top: '50%', transform: 'translate(-50%, -50%)', width: 'min(480px, calc(100% - 16px))' }}
      onSubmit={submit} onKeyDown={(event) => {
        if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
      }}>
      <header>
        <h2 id={titleId}>{copy.title} <span>{targetEndpoint}</span></h2>
        <button className="popover-close" type="button" aria-label={strings(language).close} onClick={onClose}>×</button>
      </header>
      <div className="mapping-fields tie-presets" style={{ alignItems: 'end' }}>
        <label>{copy.source}
          <select autoFocus value={chosen?.endpoint ?? ''} onChange={(event) => setChoice(event.target.value)}
            style={{ minWidth: 0, background: 'var(--surface)', color: 'var(--text)', padding: 5 }}>
            <option value="">{copy.choose}</option>
            {available.map(({ endpoint, label, width }) =>
              <option key={endpoint} value={endpoint}>{label || endpoint} · {width} {copy.bits}</option>)}
          </select>
        </label>
        <button type="button" disabled={!chosen} onClick={() => {
          if (!chosen) return;
          setOrder((previous) => [...previous, chosen.endpoint]);
          setChoice('');
        }}>{copy.add}</button>
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginTop: 12 }}>
        <strong id={`${titleId}-order`}>{copy.order}</strong>
        <span className="tie-width" role="status" style={{ color: width > targetWidth ? 'var(--red)' : undefined }}>
          {width} / {targetWidth} {copy.bits}
        </span>
      </div>
      <ol aria-labelledby={`${titleId}-order`} style={{ margin: 0, paddingInlineStart: 24 }}>
        {order.map((endpoint, index) => (
          <li key={`${index}:${endpoint}`}>
            <div className="tie-presets" style={{ alignItems: 'center' }}>
              <code style={{ flexGrow: 1, overflowWrap: 'anywhere' }}>{drivers.get(endpoint)?.label || endpoint}</code>
              <button type="button" aria-label={`${copy.up} ${endpoint}`} disabled={index === 0}
                onClick={() => move(index, -1)}>↑</button>
              <button type="button" aria-label={`${copy.down} ${endpoint}`} disabled={index === order.length - 1}
                onClick={() => move(index, 1)}>↓</button>
              <button type="button" aria-label={`${copy.remove} ${endpoint}`}
                onClick={() => setOrder((previous) => previous.filter((_, position) => position !== index))}>×</button>
            </div>
          </li>
        ))}
      </ol>
      <output aria-label={copy.preview} className="mapping-preview" style={{ overflowWrap: 'anywhere' }}>
        {`{${order.join(', ')}}`}
      </output>
      {error && <p className="mapping-error" role="alert">{error}</p>}
      <div className="tie-presets">
        {!!initialSources?.length && <button type="button" className="menu-delete" disabled={pending}
          onClick={() => onApply(targetEndpoint, [])}>{copy.clear}</button>}
        <button type="submit" className="mapping-apply" disabled={!valid || pending}>{copy.apply}</button>
      </div>
    </form>
  );
}
