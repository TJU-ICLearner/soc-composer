import { useId, useRef, useState, type FormEvent } from 'react';
import { inferSignalKind } from '../graph';
import { strings } from '../i18n';
import type { CanvasEdge, Language } from '../types';
import { useCanvasPopover } from './useCanvasPopover';

interface Props {
  wire: CanvasEdge & { invert?: boolean };
  language: Language;
  readOnly: boolean;
  x: number;
  y: number;
  tracing: boolean;
  onRenameNet: (netId: string, newName: string) => void;
  onDelete: (connIds: string[]) => void;
  onEditMapping?: () => void;
  onToggleInvert?: (connId: string, invert: boolean) => void;
  onToggleTrace: () => void;
  onClose: () => void;
}

const labels = {
  en: { trace: 'Trace Path', rename: 'Rename Net', invert: '~ Invert', map: 'Map Width',
    delete: 'Delete', apply: 'Apply', invalid: 'Enter a valid Verilog identifier.' },
  zh: { trace: '追踪路径', rename: '重命名信号', invert: '~ 取反', map: '位宽映射',
    delete: '删除', apply: '应用', invalid: '请输入有效的 Verilog 标识符。' },
};

export function EdgeActionMenu(props: Props) {
  return <EdgeActions key={props.wire.id} {...props} />;
}

function EdgeActions({ wire, language, readOnly, x, y, tracing, onRenameNet, onDelete,
  onEditMapping, onToggleInvert, onToggleTrace, onClose }: Props) {
  const [draft, setDraft] = useState<string>();
  const form = useRef<HTMLFormElement>(null);
  const renameButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const errorId = useId();
  const copy = labels[language];
  const kind = inferSignalKind(wire, wire.isBus ? wire.label.split(' · ')[0] : '');
  const name = (wire.isBus ? wire.label : wire.netName) || wire.label || wire.id;
  const canRename = !readOnly && !wire.isBus && Boolean(wire.netId);
  const editing = canRename && draft !== undefined;
  const valid = draft !== undefined && /^[a-zA-Z_][a-zA-Z0-9_$]*$/.test(draft);
  const [connId] = wire.connIds;

  useCanvasPopover(form, x, y);

  function finishRename() {
    setDraft(undefined);
    renameButton.current?.focus({ preventScroll: true });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!editing || !valid || draft === undefined) return;
    if (draft !== wire.netName) onRenameNet(wire.netId, draft);
    finishRename();
  }

  return (
    <form role="dialog" aria-labelledby={titleId} ref={form} tabIndex={-1} onSubmit={submit}
      className="mapping-popover edge-action-menu nodrag nopan"
      style={{ width: 'max-content', maxWidth: 'calc(100% - 16px)' }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.stopPropagation();
        if (editing) finishRename();
        else onClose();
      }}>
      <header>
        <h2 id={titleId} style={{ overflowWrap: 'anywhere' }}>{name}</h2>
        <span className={`tie-width signal-${kind}`} style={{ color: 'var(--signal-color)' }}>
          {strings(language).signalLabels[kind]}
        </span>
        <button className="popover-close" type="button" aria-label={strings(language).close} onClick={onClose}>×</button>
      </header>
      <div className="tie-presets">
        <button type="button" aria-pressed={tracing} onClick={onToggleTrace}>{copy.trace}</button>
        {canRename && <button type="button" ref={renameButton} aria-expanded={editing}
          onClick={() => setDraft(editing ? undefined : wire.netName)}>{copy.rename}</button>}
        {!readOnly && !wire.isBus && !wire.isInout && connId && onToggleInvert &&
          <button type="button" aria-pressed={Boolean(wire.invert)}
            onClick={() => onToggleInvert(connId, !wire.invert)}>{copy.invert}</button>}
        {!readOnly && onEditMapping && <button type="button" onClick={onEditMapping}>{copy.map}</button>}
        {!readOnly && <button type="button" style={{ color: 'var(--red, #b91c3c)' }}
          onClick={() => onDelete(wire.connIds)}><span aria-hidden="true">⌫ </span>{copy.delete}</button>}
      </div>
      {editing && <>
        <label>{copy.rename}
          <input autoFocus value={draft} spellCheck={false} autoComplete="off" aria-invalid={!valid}
            aria-describedby={valid ? undefined : errorId} onFocus={(event) => event.target.select()}
            onChange={(event) => setDraft(event.target.value)} />
        </label>
        {!valid && <p role="status" id={errorId} className="mapping-error">{copy.invalid}</p>}
        <button type="submit" className="mapping-apply" disabled={!valid}>{copy.apply}</button>
      </>}
    </form>
  );
}
