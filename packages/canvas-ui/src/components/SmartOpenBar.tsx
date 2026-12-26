import { useState } from 'react';
import type { Issue, Language, OpenProgress, SessionMode } from '../types';

const labels = {
  en: {
    draft: 'Draft (Unsaved)', inspect: 'Inspect · Read-only', save: 'Save as .soc.yaml',
    issues: (count: number) => `${count} ${count === 1 ? 'issue' : 'issues'}`,
    phases: ['Scanning files', 'Parsing units', 'Building hierarchy'], cancel: 'Cancel', cancelling: 'Cancelling…',
  },
  zh: {
    draft: '草稿（未保存）', inspect: '只读透视', save: '另存为 .soc.yaml',
    issues: (count: number) => `${count} 个问题`,
    phases: ['扫描文件', '解析单元', '建立层次'], cancel: '取消', cancelling: '正在取消…',
  },
};

export function SmartOpenBar({ progress, mode, issues = [], language, onCancel, onSave, pending, error }: {
  progress?: OpenProgress; mode?: SessionMode; issues?: Issue[]; language: Language;
  onCancel: (scanId: string) => void; onSave?: () => void; pending?: boolean; error?: string;
}) {
  const [cancelledScan, setCancelledScan] = useState<string>();
  const [showIssues, setShowIssues] = useState(false);
  const copy = labels[language];
  const phase = progress ? Math.max(0, ['walk', 'parse', 'elaborate'].indexOf(progress.phase)) : -1;
  const canSave = mode === 'draft' || mode === 'inspect';
  if (!progress && !canSave && !issues.length && !error) return null;

  return <div className="smart-open-bar">
    {progress && <section className="smart-open-progress" aria-label={copy.phases[phase]}>
      <ol>{copy.phases.map((label, index) => <li key={label} data-done={index < phase}
        aria-current={index === phase ? 'step' : undefined}>{label}</li>)}</ol>
      <progress aria-label={copy.phases[phase]} max={progress.total && progress.total > 0 ? progress.total : undefined}
        value={progress.total && progress.total > 0 ? progress.done : undefined} />
      <button type="button" disabled={cancelledScan === progress.scanId} onClick={() => {
        setCancelledScan(progress.scanId);
        onCancel(progress.scanId);
      }}>{cancelledScan === progress.scanId ? copy.cancelling : copy.cancel}</button>
    </section>}
    {(canSave || issues.length > 0) && <div className="smart-open-status">
      {canSave && <><span>{copy[mode]}</span>
        <button type="button" disabled={pending || !onSave} onClick={onSave}>{copy.save}</button></>}
      {issues.length > 0 && <button type="button" className="issue-count" aria-expanded={showIssues}
        onClick={() => setShowIssues(!showIssues)}>{copy.issues(issues.length)}</button>}
    </div>}
    {showIssues && issues.length > 0 && <IssueList issues={issues} />}
    {error && <p role="alert" className="mapping-error">{error}</p>}
  </div>;
}

export function IssueList({ issues }: { issues: Issue[] }) {
  return <ul className="issue-list">{issues.map(({ code, severity, message, path, line, expression }, index) =>
    <li key={`${code}-${index}`} data-severity={severity}>
      {message}{expression && <code> {expression}</code>}
      {path && <small>{path}{line ? `:${line}` : ''}</small>}
    </li>)}</ul>;
}
