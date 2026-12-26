import { useId, useRef, useState, type FormEvent } from 'react';
import { strings } from '../i18n';
import type { CanvasNode, InstancePreview, Language } from '../types';
import { IssueList } from './SmartOpenBar';
import { useCanvasPopover } from './useCanvasPopover';

type InstanceValues = { instanceName: string; newName: string; params: Record<string, string> };

interface Props {
  node: CanvasNode;
  language: Language;
  x: number;
  y: number;
  existingNames: string[];
  onSave: (payload: InstanceValues) => void;
  onPreview?: (payload: InstanceValues) => void;
  preview?: InstancePreview;
  pending?: boolean;
  error?: string;
  onDuplicate: (instanceName: string) => void;
  onDelete: (instanceName: string) => void;
  onClose: () => void;
}

const labels = {
  en: { edit: 'Edit Instance', name: 'Instance Name', params: 'Parameters', parameter: 'Parameter Name',
    value: 'Value', add: 'Add Parameter', remove: 'Remove Parameter', apply: 'Apply', duplicate: 'Duplicate',
    delete: 'Delete', confirm: 'Confirm Delete?', invalid: 'Enter a valid Verilog identifier.',
    collision: 'An instance with this name already exists.', invalidParams: 'Enter unique Verilog parameter names and non-empty values.',
    preview: 'Preview Changes', default: 'Default expression', effective: 'Effective value', override: 'Override',
    affected: (count: number) => `${count} affected ${count === 1 ? 'connection' : 'connections'}` },
  zh: { edit: '编辑实例', name: '实例名称', params: '参数', parameter: '参数名',
    value: '值', add: '添加参数', remove: '移除参数', apply: '应用', duplicate: '复制实例',
    delete: '删除实例', confirm: '确认删除？', invalid: '请输入有效的 Verilog 标识符。',
    collision: '已存在同名实例。', invalidParams: '请输入唯一的 Verilog 参数名和非空参数值。',
    preview: '预览修改', default: '默认表达式', effective: '有效值', override: '覆盖值',
    affected: (count: number) => `影响 ${count} 条连接` },
};

const identifier = /^[a-zA-Z_][a-zA-Z0-9_$]*$/;

export function InstanceEditPopover(props: Props) {
  return <InstanceEditor key={props.node.id} {...props} />;
}

function InstanceEditor({ node, language, x, y, existingNames, onSave, onPreview, preview, pending, error,
  onDuplicate, onDelete, onClose }: Props) {
  const copy = labels[language];
  const [name, setName] = useState(node.id);
  const declared = new Map(node.parameters?.map((parameter) => [parameter.name, parameter]));
  const [overrides, setOverrides] = useState(() => Object.fromEntries(Object.entries(node.params)
    .filter(([name]) => declared.get(name)?.overridable)));
  const [rows, setRows] = useState(() => Object.entries(node.params)
    .filter(([name]) => !declared.get(name)?.overridable)
    .map(([key, value], id) => ({ id, key, value })));
  const [previewedValues, setPreviewedValues] = useState<string>();
  const nextId = useRef(rows.length);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const titleId = useId();
  const nameErrorId = useId();
  const paramsErrorId = useId();
  const nameError = !identifier.test(name) ? copy.invalid
    : name !== node.id && existingNames.includes(name) ? copy.collision : '';
  const keys = rows.map((row) => row.key);
  const invalidParams = new Set(keys).size !== rows.length || keys.some((key) => declared.has(key)) ||
    rows.some(({ key, value }) => !identifier.test(key) || !value.trim());
  const values = { instanceName: node.id, newName: name, params: {
    ...Object.fromEntries(rows.map(({ key, value }) => [key, value])),
    ...Object.fromEntries(Object.entries(overrides).filter(([, value]) => value.trim())),
  } };
  const signature = JSON.stringify(values);
  const currentPreview = signature === previewedValues ? preview : undefined;
  const valid = !nameError && !invalidParams && !pending;
  const canSave = valid && (!onPreview || Boolean(currentPreview && !currentPreview.issues.some(({ severity }) => severity === 'error')));
  const previewValues = new Map(currentPreview?.parameters.map(({ name, effective }) => [name, effective]));

  useCanvasPopover(form, x, y);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (canSave) onSave(values);
  }

  function updateRow(id: number, field: 'key' | 'value', value: string) {
    setRows((previous) => previous.map((row) => row.id === id ? { ...row, [field]: value } : row));
    setConfirmDelete(false);
  }

  return (
    <form className="mapping-popover instance-edit-popover nodrag nopan" ref={form} tabIndex={-1}
      role="dialog" aria-labelledby={titleId} onSubmit={submit} onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.stopPropagation();
        if (confirmDelete) setConfirmDelete(false);
        else onClose();
      }}>
      <header>
        <h2 id={titleId}>{copy.edit} <span>{node.subtitle}</span></h2>
        <button type="button" className="popover-close" aria-label={strings(language).close} onClick={onClose}>×</button>
      </header>
      <label>{copy.name}
        <input value={name} autoComplete="off" spellCheck={false} aria-invalid={Boolean(nameError)}
          aria-describedby={nameError ? nameErrorId : undefined}
          onChange={(event) => { setName(event.target.value); setConfirmDelete(false); }} />
      </label>
      {nameError && <p role="status" id={nameErrorId} className="mapping-error">{nameError}</p>}
      <fieldset aria-describedby={invalidParams ? paramsErrorId : undefined}
        style={{ border: 0, padding: 0, margin: '12px 0 0', minWidth: 0 }}>
        <legend style={{ fontSize: 12, padding: 0 }}>{copy.params}</legend>
        {[...declared.values()].map(({ name, defaultExpr, effective, overridable }) => <div key={name} className="parameter-meta">
          <strong>{name}</strong>
          <dl><div><dt>{copy.default}</dt><dd>{defaultExpr}</dd></div>
            <div><dt>{copy.effective}</dt><dd>{previewValues.get(name) ?? effective}</dd></div></dl>
          {overridable && <label>{copy.override}
            <input value={overrides[name] ?? ''} aria-label={`${name} ${copy.override}`}
              autoComplete="off" spellCheck={false} placeholder={defaultExpr} disabled={pending}
              onChange={(event) => setOverrides({ ...overrides, [name]: event.target.value })} />
          </label>}
        </div>)}
        {rows.map((row, index) => (
          <div className="mapping-fields" key={row.id} style={{ flexWrap: 'nowrap', alignItems: 'end' }}>
            <label>{copy.parameter}
              <input aria-label={`${copy.parameter} ${index + 1}`} value={row.key} spellCheck={false}
                autoComplete="off" aria-invalid={!identifier.test(row.key) || keys.indexOf(row.key) !== keys.lastIndexOf(row.key)}
                onChange={(event) => updateRow(row.id, 'key', event.target.value)} />
            </label>
            <label>{copy.value}
              <input aria-label={`${copy.value} ${index + 1}`} value={row.value} spellCheck={false}
                autoComplete="off" aria-invalid={!row.value.trim()}
                onChange={(event) => updateRow(row.id, 'value', event.target.value)} />
            </label>
            <button type="button" className="popover-close" aria-label={`${copy.remove} ${index + 1}`}
              onClick={() => {
                setRows((previous) => previous.filter(({ id }) => id !== row.id));
                setConfirmDelete(false);
              }}>×</button>
          </div>
        ))}
        {invalidParams && <p role="status" id={paramsErrorId} className="mapping-error">{copy.invalidParams}</p>}
      </fieldset>
      <div className="tie-presets">
        {!node.parameters && <button type="button" onClick={() => {
          const row = { id: nextId.current++, key: '', value: '' };
          setRows((previous) => [...previous, row]);
          setConfirmDelete(false);
        }}>{copy.add}</button>}
        <button type="button" disabled={pending} onClick={() => { setConfirmDelete(false); onDuplicate(node.id); }}>{copy.duplicate}</button>
        <button type="button" disabled={pending} className="menu-delete" onClick={() => {
          setConfirmDelete(!confirmDelete);
          if (confirmDelete) onDelete(node.id);
        }}>{confirmDelete ? copy.confirm : copy.delete}</button>
      </div>
      {currentPreview && <section className="instance-preview">
        <p role="status">{copy.affected(currentPreview.affectedConnIds.length)}</p>
        {!!currentPreview.affectedConnIds.length && <ul>
          {currentPreview.affectedConnIds.map((id) => <li key={id}><code>{id}</code></li>)}
        </ul>}
        {currentPreview.issues.length > 0 && <IssueList issues={currentPreview.issues} />}
      </section>}
      {error && <p role="alert" className="mapping-error">{error}</p>}
      <div className="tie-presets">
        {onPreview && <button type="button" disabled={!valid} onClick={() => {
          setPreviewedValues(signature);
          onPreview(values);
        }}>{copy.preview}</button>}
        <button type="submit" className="mapping-apply" disabled={!canSave}>{copy.apply}</button>
      </div>
    </form>
  );
}
