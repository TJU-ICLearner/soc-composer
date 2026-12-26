import { useRef, useState, type FormEvent } from 'react';
import { strings } from '../i18n';
import type { ConnectMessage, Language, WidthMismatchPrompt } from '../types';
import { useCanvasPopover } from './useCanvasPopover';

const extensions = ['EXTEND_ZERO', 'EXTEND_CUSTOM', 'EXTEND_SIGN'] as const;
const reductions = ['TRUNCATE', 'PART_SELECT', 'BIT_SELECT'] as const;
type Mode = typeof extensions[number] | typeof reductions[number];
type MappingFields = Pick<ConnectMessage, 'widthMapping' | 'msb' | 'lsb' | 'customPad' | 'replaceExisting'>;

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

export function WidthMappingPopover({ prompt, language, pending, failure, onClose, onApply }: {
  prompt: WidthMismatchPrompt;
  language: Language;
  pending?: boolean;
  failure?: string;
  onClose: () => void;
  onApply: (fields: MappingFields) => void;
}) {
  const copy = strings(language);
  const { sourceWidth: source, targetWidth: target } = prompt;
  const modes = validModes(prompt);
  const [mode, setMode] = useState<Mode | undefined>(() => modes.find((option) => option === prompt.initialMapping) ?? modes[0]);
  const [pad, setPad] = useState(prompt.initialPad ?? '');
  const [msb, setMsb] = useState(String(prompt.initialMsb ?? target - 1));
  const [lsb, setLsb] = useState(String(prompt.initialLsb ?? 0));
  const form = useRef<HTMLFormElement>(null);
  const preview = mode && previewMapping(mode, source, target, pad,
    msb === '' ? NaN : Number(msb), lsb === '' ? NaN : Number(lsb));
  const error = mode === 'EXTEND_CUSTOM' ? copy.badPad(target - source)
    : mode === 'PART_SELECT' ? copy.badSlice(target) : mode === 'BIT_SELECT' ? copy.badIndex(source) : '';

  useCanvasPopover(form, prompt.screenX, prompt.screenY);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (preview) onApply(prompt.replaceExisting === undefined ? preview.fields :
      { ...preview.fields, replaceExisting: prompt.replaceExisting });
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
      {failure && <p role="alert" className="mapping-error">{failure}</p>}
      <button type="submit" className="mapping-apply" disabled={!preview || pending}>{copy.applyMapping}</button>
    </form>
  );
}
