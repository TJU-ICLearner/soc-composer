import { useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { strings } from '../i18n';
import type { ConnectMessage, Language, WidthMismatchPrompt } from '../types';

const extensions = ['EXTEND_ZERO', 'EXTEND_CUSTOM', 'EXTEND_SIGN'] as const;
const reductions = ['TRUNCATE', 'PART_SELECT', 'BIT_SELECT'] as const;
type Mode = typeof extensions[number] | typeof reductions[number];
type MappingFields = Pick<ConnectMessage, 'widthMapping' | 'msb' | 'lsb' | 'customPad'>;

export function validModes(prompt: WidthMismatchPrompt): Mode[] {
  const { sourceWidth: source, targetWidth: target, allowedMappings } = prompt;
  if (Math.min(source, target) < 1 || source === target) return [];
  const candidates = target > source ? extensions : reductions;
  return candidates.filter((mode) => mode !== 'BIT_SELECT' || target === 1)
    .filter((mode) => allowedMappings.includes(mode));
}

export function previewMapping(mode: Mode, source: number, target: number, pad: string, msb: number, lsb: number) {
  const fields: MappingFields = { widthMapping: mode };
  const padWidth = target - source;
  switch (mode) {
    case 'EXTEND_ZERO': return { fields, expression: `{{${padWidth}{1'b0}}, src}` };
    case 'EXTEND_SIGN': return { fields, expression: `{{${padWidth}{src[${source - 1}]}}, src}` };
    case 'EXTEND_CUSTOM': {
      const match = /^(?:(\d+)'b)?([01xz]+)$/i.exec(pad.replace(/\s/g, ''));
      if (!match || match[2].length !== padWidth || (match[1] && Number(match[1]) !== padWidth)) return undefined;
      const customPad = `${padWidth}'b${match[2].toLowerCase()}`;
      return { fields: { ...fields, customPad }, expression: `{${customPad}, src}` };
    }
    case 'TRUNCATE': return { fields, expression: `src[${target - 1}:0]` };
    case 'PART_SELECT':
      if (!Number.isInteger(msb) || !Number.isInteger(lsb) || lsb < 0 || msb >= source || msb - lsb + 1 !== target) return undefined;
      return { fields: { ...fields, msb, lsb }, expression: `src[${msb}:${lsb}]` };
    case 'BIT_SELECT':
      if (target !== 1 || !Number.isInteger(lsb) || lsb < 0 || lsb >= source) return undefined;
      return { fields: { ...fields, lsb }, expression: `src[${lsb}]` };
  }
}

export function WidthMappingPopover({ prompt, language, onClose, onApply }: {
  prompt: WidthMismatchPrompt;
  language: Language;
  onClose: () => void;
  onApply: (fields: MappingFields) => void;
}) {
  const copy = strings(language);
  const { sourceWidth: source, targetWidth: target } = prompt;
  const modes = validModes(prompt);
  const [mode, setMode] = useState<Mode | undefined>(modes[0]);
  const [pad, setPad] = useState('');
  const [msb, setMsb] = useState(String(target - 1));
  const [lsb, setLsb] = useState('0');
  const form = useRef<HTMLFormElement>(null);
  const preview = mode && previewMapping(mode, source, target, pad,
    msb === '' ? NaN : Number(msb), lsb === '' ? NaN : Number(lsb));
  const error = mode === 'EXTEND_CUSTOM' ? copy.badPad(target - source)
    : mode === 'PART_SELECT' ? copy.badSlice(target) : mode === 'BIT_SELECT' ? copy.badIndex(source) : '';

  useLayoutEffect(() => {
    const element = form.current;
    const container = element?.parentElement;
    if (!element || !container) return;
    function place() {
      if (!element || !container) return;
      const width = container.clientWidth;
      const height = container.clientHeight;
      const containerBounds = container.getBoundingClientRect();
      const dropX = containerBounds.left + prompt.screenX;
      const dropY = containerBounds.top + prompt.screenY;
      const card = Array.from(container.querySelectorAll('.ip-card'), (node) => node.getBoundingClientRect())
        .find((bounds) => dropX >= bounds.left - 8 && dropX <= bounds.right + 8 &&
          dropY >= bounds.top && dropY <= bounds.bottom);
      const left = prompt.screenX - element.offsetWidth - 14;
      const right = prompt.screenX + 14;
      const preferLeft = card && dropX < (card.left + card.right) / 2;
      const x = (preferLeft && left >= 8) || right + element.offsetWidth > width - 8 ? left : right;
      element.style.left = `${Math.max(8, Math.min(x, width - element.offsetWidth - 8))}px`;
      element.style.top = `${Math.max(8, Math.min(prompt.screenY + 10, height - element.offsetHeight - 8))}px`;
    }
    place();
    element.focus({ preventScroll: true });
    const observer = new ResizeObserver(place);
    observer.observe(container);
    observer.observe(element);
    return () => observer.disconnect();
  }, [prompt.screenX, prompt.screenY]);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (preview) onApply(preview.fields);
  }

  return (
    <form className="mapping-popover" role="dialog" aria-labelledby="mapping-title" tabIndex={-1}
      ref={form} onSubmit={submit} onKeyDown={(event) => {
        if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
      }}>
      <header>
        <h2 id="mapping-title">{copy.widthMapping} <span>({source}b → {target}b)</span></h2>
        <button type="button" className="popover-close" onClick={onClose} aria-label={copy.close}>×</button>
      </header>
      <div className="mapping-modes">
        {modes.map((option) => <button type="button" key={option} aria-pressed={mode === option}
          onClick={() => setMode(option)}>{option}</button>)}
      </div>
      {mode === 'EXTEND_CUSTOM' && <label>{copy.padBits}
        <input value={pad} placeholder={`${target - source}'b…`} onChange={(event) => setPad(event.target.value)} />
      </label>}
      {(mode === 'PART_SELECT' || mode === 'BIT_SELECT') && <div className="mapping-fields">
        {mode === 'PART_SELECT' && <label>MSB<input type="number" min={0} max={source - 1} value={msb}
          onChange={(event) => setMsb(event.target.value)} /></label>}
        <label>{mode === 'BIT_SELECT' ? 'INDEX' : 'LSB'}<input type="number" min={0} max={source - 1} value={lsb}
          onChange={(event) => setLsb(event.target.value)} /></label>
      </div>}
      {preview ? <output className="mapping-preview">{preview.expression}</output>
        : error && <p className="mapping-error">{error}</p>}
      <button type="submit" className="mapping-apply" disabled={!preview}>{copy.applyMapping}</button>
    </form>
  );
}
