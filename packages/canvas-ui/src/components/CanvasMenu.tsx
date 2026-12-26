import { useRef, useState } from 'react';
import { strings } from '../i18n';
import type { CanvasNode, CanvasRegion, IpTreeEntry, Language } from '../types';
import { useCanvasPopover } from './useCanvasPopover';

const actions = {
  en: { add: 'Quick Add IP…', search: 'Search IP library…', edit: 'Edit Instance & Params', duplicate: 'Duplicate',
    enter: 'Enter Sub-Layer', rtl: 'Open RTL', delete: 'Delete', confirm: 'Confirm Delete', empty: 'No matching IP packages' },
  zh: { add: '快速添加 IP…', search: '搜索 IP 库…', edit: '编辑实例和参数', duplicate: '复制实例',
    enter: '进入子层', rtl: '打开 RTL', delete: '删除', confirm: '确认删除', empty: '没有匹配的 IP 包' },
};

export function CanvasMenu({ language, x, y, packages, node, readOnly, pending, error, onAdd, onEdit,
  onDuplicate, onEnter, onOpenRtl, onDelete, onClose, region, onGroup, onUngroup }: {
  language: Language; x: number; y: number; packages: IpTreeEntry[]; node?: CanvasNode; region?: CanvasRegion; readOnly?: boolean;
  pending?: boolean; error?: string;
  onAdd: (id: string) => void; onEdit: () => void; onDuplicate: () => void; onEnter: () => void;
  onOpenRtl: () => void; onDelete: () => void; onClose: () => void;
  onGroup?: (label: string) => void; onUngroup?: () => void;
}) {
  const form = useRef<HTMLFormElement>(null);
  const [adding, setAdding] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [query, setQuery] = useState('');
  const [groupName, setGroupName] = useState<string>();
  const copy = actions[language];
  const labels = strings(language);
  const matches = adding ? packages.filter(({ label, topModule, sourcePath }) =>
    [label, topModule, sourcePath].some((value) => value.toLowerCase().includes(query.trim().toLowerCase()))) : [];
  useCanvasPopover(form, x, y);
  return <form ref={form} tabIndex={-1} role="dialog" aria-label={node?.id ?? region?.label ?? copy.add}
    className="mapping-popover canvas-menu nodrag nopan" onSubmit={(event) => {
      event.preventDefault();
      if (pending) return;
      if (groupName?.trim()) onGroup?.(groupName.trim());
      else if (adding && matches.length) onAdd(matches[0].id);
    }} onKeyDown={(event) => {
      if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
    }}>
    <header><h2>{node?.title ?? region?.label ?? copy.add}</h2>
      <button type="button" className="popover-close" aria-label={labels.close} onClick={onClose}>×</button>
    </header>
    {groupName !== undefined ? <>
      <input autoFocus aria-label={labels.regionName} placeholder={labels.regionName} value={groupName}
        disabled={pending} onChange={(event) => setGroupName(event.target.value)} />
      <button type="submit" className="mapping-apply" disabled={pending || !groupName.trim()}>{labels.groupRegion}</button>
    </> : node ? <div className="canvas-menu-actions">
      {!readOnly && <><button type="button" onClick={onEdit}>{copy.edit}</button>
        <button type="button" disabled={pending} onClick={onDuplicate}>{copy.duplicate}</button></>}
      {node.hasChildren && <button type="button" onClick={onEnter}>{copy.enter}</button>}
      {node.sourceFile && <button type="button" onClick={onOpenRtl}>{copy.rtl}</button>}
      {!readOnly && onGroup && <button type="button" disabled={pending} onClick={() => setGroupName('')}>{labels.groupRegion}</button>}
      {!readOnly && onUngroup && <button type="button" disabled={pending} onClick={onUngroup}>{labels.ungroupRegion}</button>}
      {!readOnly && <button type="button" disabled={pending} className="menu-delete" onClick={() => {
        if (confirmDelete) onDelete();
        else setConfirmDelete(true);
      }}>{confirmDelete ? copy.confirm : copy.delete}</button>}
    </div> : region ? <div className="canvas-menu-actions">
      {!readOnly && onUngroup && <button type="button" disabled={pending} onClick={onUngroup}>{labels.ungroupRegion}</button>}
    </div> : adding ? <>
      <input autoFocus aria-label={copy.search} placeholder={copy.search} value={query} disabled={pending}
        onChange={(event) => setQuery(event.target.value)} />
      <ul className="canvas-library">{matches.map((entry) => <li key={entry.id}>
        <button type="button" disabled={pending} onClick={() => onAdd(entry.id)}>
          {entry.label}<small>{entry.topModule} · {entry.sourcePath}</small>
        </button>
      </li>)}</ul>
      {!matches.length && <p role="status">{copy.empty}</p>}
    </> : <div className="canvas-menu-actions">
      <button type="button" onClick={() => setAdding(true)}>{copy.add}</button>
      {!readOnly && onGroup && <button type="button" disabled={pending} onClick={() => setGroupName('')}>{labels.groupRegion}</button>}
    </div>}
    {error && <p role="alert" className="mapping-error">{error}</p>}
  </form>;
}
