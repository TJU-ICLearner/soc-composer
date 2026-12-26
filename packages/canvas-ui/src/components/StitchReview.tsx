import { useId, useMemo, useState } from 'react';
import { strings } from '../i18n';
import type { Language, StitchChoice, StitchPlan, StitchRow } from '../types';
import { IssueList } from './SmartOpenBar';
import { previewMapping, validModes } from './WidthMappingPopover';

const labels = {
  en: {
    title: 'Smart Connect Review', clocks: 'Clock / Reset', bus: 'Bus', exact: 'Exact Signal', width: 'Width Mismatch',
    blocked: 'Blocked / Ambiguous', all: 'Select All Ready', apply: 'Apply Selected', loading: 'Finding candidate connections…',
    empty: 'No connections are ready. Review the reasons below or narrow the scope and try again.',
    mapping: 'Select width mapping', unmatched: 'Unmatched endpoints', scope: 'Instance scope', allInstances: 'All instances',
    domain: 'Clock domain', unknownDomain: 'Unspecified', replan: 'Replan',
  },
  zh: {
    title: '审核智能连线', clocks: '时钟 / 复位', bus: '总线', exact: '精确信号', width: '位宽不匹配',
    blocked: '阻止 / 有歧义', all: '选择所有就绪项', apply: '应用所选', loading: '正在查找候选连接…',
    empty: '没有就绪的连接。请查看下方原因，或缩小范围后重试。',
    mapping: '选择位宽映射', unmatched: '未匹配端口', scope: '实例范围', allInstances: '所有实例',
    domain: '时钟域', unknownDomain: '未指定', replan: '重新规划',
  },
};
const sections = ['clocks', 'bus', 'exact', 'width', 'blocked'] as const;
const selectable = (row: StitchRow) => row.status !== 'blocked' && row.status !== 'already';

function section(row: StitchRow): typeof sections[number] {
  if (row.status === 'width') return 'width';
  if (row.status !== 'ready') return 'blocked';
  if (/clk|clock|rst|reset/i.test(row.rule)) return 'clocks';
  if (/bus|interface/i.test(row.rule)) return 'bus';
  return 'exact';
}

export function StitchReview({ plan, language, pending, error, onHighlight, onApply, onClose, onReplan, owners = [] }: {
  plan?: StitchPlan; language: Language; pending?: boolean; error?: string;
  onHighlight: (source: string, target: string) => void;
  onApply: (selected: StitchChoice[]) => void; onClose: () => void;
  onReplan?: (owners: string[], domains: Record<string, string>) => void; owners?: string[];
}) {
  const copy = labels[language];
  const titleId = useId();
  const [ownerFilter, setOwnerFilter] = useState<string[]>([]);
  const [domains, setDomains] = useState<Record<string, string>>({});

  return <section role="dialog" aria-labelledby={titleId} className="mapping-popover stitch-review nodrag nopan"
    onKeyDown={(event) => {
      if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
    }}>
    <header><h2 id={titleId}>{copy.title}</h2>
      <button type="button" className="popover-close" aria-label={strings(language).close} onClick={onClose}>×</button>
    </header>
    {onReplan && owners.length > 0 && <details className="stitch-scope">
      <summary>{copy.scope}</summary>
      <p>{copy.allInstances}</p>
      {owners.map((owner) => <div key={owner}>
        <label><input type="checkbox" checked={ownerFilter.includes(owner)} onChange={(event) => {
          setOwnerFilter(event.target.checked ? [...ownerFilter, owner] : ownerFilter.filter((item) => item !== owner));
        }} /> {owner}</label>
        <input type="text" aria-label={`${copy.domain} · ${owner}`} placeholder={copy.unknownDomain}
          value={domains[owner] ?? ''} onChange={(event) => setDomains({ ...domains, [owner]: event.target.value })} />
      </div>)}
      <button type="button" disabled={pending} onClick={() => onReplan(ownerFilter, Object.fromEntries(
        Object.entries(domains).map(([owner, domain]) => [owner, domain.trim()]).filter(([, domain]) => domain),
      ))}>{copy.replan}</button>
    </details>}
    {error && <p className="mapping-error" role="alert">{error}</p>}
    {plan ? <ReviewRows key={plan.planId} {...{ plan, language, pending, onHighlight, onApply }} /> :
      pending && <p role="status">{copy.loading}</p>}
  </section>;
}

function ReviewRows({ plan, language, pending, onHighlight, onApply }: {
  plan: StitchPlan; language: Language; pending?: boolean;
  onHighlight: (source: string, target: string) => void; onApply: (selected: StitchChoice[]) => void;
}) {
  const copy = labels[language];
  const ready = useMemo(() => plan.rows.filter((row) => row.status === 'ready'), [plan]);
  const [selected, setSelected] = useState(() => {
    const targets = new Set<string>();
    const ids = new Set<string>();
    for (const row of ready) {
      if (row.checked && row.confidence === 'high' && !targets.has(row.target)) {
        targets.add(row.target);
        ids.add(row.id);
      }
    }
    return ids;
  });
  const [mappings, setMappings] = useState<Record<string, StitchChoice | undefined>>({});
  const choices = plan.rows.flatMap((row) => selected.has(row.id) && selectable(row)
    ? row.status === 'width' ? mappings[row.id] ? [mappings[row.id]!] : [] : [{ id: row.id }]
    : []);
  const canApply = choices.length > 0 && choices.length === selected.size;
  return <>
    <div className="stitch-review-rows">
      {!ready.length && <p role="status">{copy.empty}</p>}
      {plan.issues.length > 0 && <IssueList issues={plan.issues} />}
      {sections.map((category) => {
        const rows = plan.rows.filter((row) => section(row) === category);
        return rows.length > 0 && <section key={category}>
          <h3>{copy[category]}</h3>
          {rows.map((row) => <div className="stitch-row" key={row.id}>
            <input type="checkbox" aria-label={`${row.source} → ${row.target}`}
              disabled={pending || !selectable(row) || (row.status === 'width' && !row.allowedMappings.length)}
              checked={selected.has(row.id)} onChange={(event) => {
                const next = new Set(selected);
                if (event.target.checked) {
                  for (const other of plan.rows) if (other.target === row.target) next.delete(other.id);
                  next.add(row.id);
                } else next.delete(row.id);
                setSelected(next);
              }} />
            <div>
              <button type="button" className="stitch-endpoints" onClick={() => onHighlight(row.source, row.target)}>
                {row.source} → {row.target}
              </button>
              <small>{row.sourceWidth ?? '?'}b → {row.targetWidth ?? '?'}b · {row.reason}</small>
              {row.status === 'width' && row.sourceWidth != null && row.targetWidth != null &&
                <StitchMapping row={row} language={language} disabled={pending}
                  onChange={(choice) => {
                    setMappings((previous) => ({ ...previous, [row.id]: choice }));
                    if (choice) {
                      setSelected((previous) => {
                        if (previous.has(row.id)) return previous;
                        const next = new Set(previous);
                        for (const other of plan.rows) if (other.target === row.target) next.delete(other.id);
                        next.add(row.id);
                        return next;
                      });
                    }
                  }} />}
            </div>
          </div>)}
        </section>;
      })}
      {plan.unmatched.length > 0 && <details>
        <summary>{copy.unmatched} ({plan.unmatched.length})</summary>
        <ul>{plan.unmatched.map((endpoint) => <li key={endpoint}>{endpoint}</li>)}</ul>
      </details>}
    </div>
    <footer>
      <button type="button" disabled={pending || !ready.length} onClick={() => setSelected((previous) => {
        const targets = new Set<string>();
        const next = new Set<string>();
        for (const row of [...ready, ...plan.rows.filter((row) => previous.has(row.id))]) {
          if (!targets.has(row.target)) { targets.add(row.target); next.add(row.id); }
        }
        return next;
      })}>{copy.all}</button>
      <button type="button" className="mapping-apply" disabled={pending || !canApply}
        onClick={() => onApply(choices)}>{copy.apply} ({choices.length})</button>
    </footer>
  </>;
}

function StitchMapping({ row, language, disabled, onChange }: {
  row: StitchRow; language: Language; disabled?: boolean; onChange: (choice?: StitchChoice) => void;
}) {
  const source = row.sourceWidth!;
  const target = row.targetWidth!;
  const modes = validModes({ source: row.source, target: row.target, sourceWidth: source, targetWidth: target,
    allowedMappings: row.allowedMappings, screenX: 0, screenY: 0 });
  const [fields, setFields] = useState({ mode: '', msb: String(target - 1), lsb: '0', pad: '' });

  function change(next: typeof fields) {
    setFields(next);
    const mode = modes.find((value) => value === next.mode);
    const mapping = mode && previewMapping(mode, source, target, next.pad,
      next.msb === '' ? NaN : Number(next.msb), next.lsb === '' ? NaN : Number(next.lsb));
    onChange(mapping ? { id: row.id, widthMapping: mode, msb: mapping.fields.msb ?? undefined,
      lsb: mapping.fields.lsb ?? undefined, customPad: mapping.fields.customPad } : undefined);
  }

  if (!modes.length) return null;
  return <fieldset className="stitch-mapping" disabled={disabled}>
    <select aria-label={labels[language].mapping} value={fields.mode}
      onChange={(event) => change({ ...fields, mode: event.target.value })}>
      <option value="">{labels[language].mapping}</option>
      {modes.map((mode) => <option key={mode}>{mode}</option>)}
    </select>
    {fields.mode === 'PART_SELECT' && <label>MSB<input type="number" value={fields.msb}
      onChange={(event) => change({ ...fields, msb: event.target.value })} /></label>}
    {(fields.mode === 'BIT_SELECT' || fields.mode === 'PART_SELECT') && <label>{fields.mode === 'BIT_SELECT' ? 'INDEX' : 'LSB'}
      <input type="number" value={fields.lsb} onChange={(event) => change({ ...fields, lsb: event.target.value })} /></label>}
    {fields.mode === 'EXTEND_CUSTOM' && <label>{strings(language).padBits}<input value={fields.pad}
      onChange={(event) => change({ ...fields, pad: event.target.value })} /></label>}
  </fieldset>;
}
