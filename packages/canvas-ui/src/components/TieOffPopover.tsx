import { useId, useRef, useState } from 'react';
import { strings } from '../i18n';
import type { HostMessage, Language, PinPort } from '../types';
import { useCanvasPopover } from './useCanvasPopover';

export type TieOffPrompt = Pick<PinPort, 'endpoint' | 'portName' | 'width' | 'tieOff'> & { screenX: number; screenY: number };
export type TieOffMessage = Extract<HostMessage, { type: 'setTieOff' }>;

const literalPattern = /^(?:\d+'(?:b[01xz?_]+|o[0-7xz?_]+|d(?:[0-9_]+|[xz?])|h[0-9a-fxz?_]+)|'[01xz]|\d+)$/i;

export function TieOffPopover({ prompt, language, pending, failure, onClose, onApply }: {
  prompt: TieOffPrompt;
  language: Language;
  pending?: boolean;
  failure?: string;
  onClose: () => void;
  onApply: (message: TieOffMessage) => void;
}) {
  const copy = strings(language);
  const titleId = useId();
  const form = useRef<HTMLFormElement>(null);
  const [value, setValue] = useState(prompt.tieOff);
  const literal = value.trim();
  const valid = literalPattern.test(literal);
  const error = literal.length > 0 && !valid;
  const width = prompt.width;
  const zero = width ? `${width}'b0` : "'0";
  const ones = width === 1 ? "1'b1" : width && width <= 64 && width % 4 === 0
    ? `${width}'h${'F'.repeat(width / 4)}` : "'1";

  useCanvasPopover(form, prompt.screenX, prompt.screenY);
  const apply = (next: string) => onApply({ type: 'setTieOff', endpoint: prompt.endpoint, value: next });

  return (
    <form className="tie-popover" role="dialog" aria-labelledby={titleId} tabIndex={-1} ref={form}
      onSubmit={(event) => { event.preventDefault(); if (valid) apply(literal); }}
      onKeyDown={(event) => {
        if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
      }}>
      <header>
        <h2 id={titleId}>{copy.tieOffValue} · <span title={prompt.portName}>{prompt.portName}</span></h2>
        {width != null && <span className="tie-width">{width}b</span>}
        <button type="button" className="popover-close" onClick={onClose} aria-label={copy.close}>×</button>
      </header>
      <div className="tie-presets">
        <button type="button" onClick={() => setValue(zero)}>{copy.zero} <code>{zero}</code></button>
        <button type="button" onClick={() => setValue(ones)}>{copy.ones} <code>{ones}</code></button>
      </div>
      <label>{copy.verilogLiteral}
        <input spellCheck={false} autoComplete="off" placeholder="8'hA5" value={value}
          aria-invalid={error} aria-describedby={error ? `${titleId}-error` : undefined}
          onChange={(event) => setValue(event.target.value)} />
      </label>
      {error && <p id={`${titleId}-error`} className="mapping-error" role="status">{copy.badLiteral}</p>}
      {failure && <p className="mapping-error" role="alert">{failure}</p>}
      <div className="tie-footer">
        {prompt.tieOff && <button type="button" className="tie-clear" disabled={pending} onClick={() => apply('')}>{copy.clearTieOff}</button>}
        <button type="submit" className="mapping-apply" disabled={!valid || pending}>{copy.applyTieOff}</button>
      </div>
    </form>
  );
}
