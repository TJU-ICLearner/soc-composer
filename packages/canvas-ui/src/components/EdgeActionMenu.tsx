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
  pending?: boolean;
  error?: string;
  awaitResult?: boolean;
  onExpandMember?: (connId: string) => void;
  onRenameNet: (netId: string, newName: string) => void;
  onDelete: (connIds: string[]) => void;
  onEditMapping?: () => void;
  onToggleInvert?: (connId: string, invert: boolean) => void;
  onToggleTrace: () => void;
  onClose: () => void;
}

const labels = {
  en: { trace: 'Trace Path', rename: 'Rename Net', invert: '~ Invert', map: 'Map Width',
    delete: 'Delete', apply: 'Apply', invalid: 'Enter a valid Verilog identifier.', member: 'Open signal',
    confirm: (count: number, bus: string) => `Delete ${count} signals in ${bus}?` },
  zh: { trace: '追踪路径', rename: '重命名信号', invert: '~ 取反', map: '位宽映射',
    delete: '删除', apply: '应用', invalid: '请输入有效的 Verilog 标识符。', member: '打开信号',
    confirm: (count: number, bus: string) => `删除 ${bus} 中的 ${count} 条信号？` },
};

export function EdgeActionMenu(props: Props) {
  return <EdgeActions key={props.wire.id} {...props} />;
}

function EdgeActions({ wire, language, readOnly, x, y, tracing, pending, error, awaitResult, onExpandMember, onRenameNet, onDelete,
  onEditMapping, onToggleInvert, onToggleTrace, onClose }: Props) {
  const [draft, setDraft] = useState<string>();
  const [confirm, setConfirm] = useState(false);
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
    if (draft !== wire.netName) {
      onRenameNet(wire.netId, draft);
      if (awaitResult) return;
    }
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
        else if (confirm) setConfirm(false);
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
        {canRename && <button type="button" ref={renameButton} disabled={pending} aria-expanded={editing}
          onClick={() => setDraft(editing ? undefined : wire.netName)}>{copy.rename}</button>}
        {!readOnly && !wire.isBus && !wire.isInout && connId && onToggleInvert &&
          <button type="button" disabled={pending} aria-pressed={Boolean(wire.invert)}
            onClick={() => onToggleInvert(connId, !wire.invert)}>{copy.invert}</button>}
        {!readOnly && onEditMapping && <button type="button" onClick={onEditMapping}>{copy.map}</button>}
        {!readOnly && !confirm && <button type="button" disabled={pending} className="menu-delete"
          onClick={() => wire.isBus && wire.connIds.length > 1 ? setConfirm(true) : onDelete(wire.connIds)}>
          <span aria-hidden="true">⌫ </span>{copy.delete}</button>}
      </div>
      {confirm && <button type="button" className="menu-delete" disabled={pending}
        onClick={() => onDelete(wire.connIds)}>{copy.confirm(new Set(wire.connIds).size, name.split(' · ')[0])}</button>}
      {wire.isBus && onExpandMember && wire.members?.some((member) => 'connId' in member) && <select
        aria-label={copy.member} value="" disabled={pending} onChange={(event) => onExpandMember(event.target.value)}>
        <option value="">{copy.member}</option>
        {wire.members.flatMap((member) => 'connId' in member
          ? [<option key={member.connId} value={member.connId}>{member.netName}</option>] : [])}
      </select>}
      {editing && <>
        <label>{copy.rename}
          <input autoFocus value={draft} spellCheck={false} autoComplete="off" aria-invalid={!valid}
            aria-describedby={valid ? undefined : errorId} onFocus={(event) => event.target.select()}
            onChange={(event) => setDraft(event.target.value)} />
        </label>
        {!valid && <p role="status" id={errorId} className="mapping-error">{copy.invalid}</p>}
        <button type="submit" className="mapping-apply" disabled={!valid || pending}>{copy.apply}</button>
      </>}
      {error && <p className="mapping-error" role="alert">{error}</p>}
    </form>
  );
}
