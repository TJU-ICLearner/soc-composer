import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { busToggleLabel, strings } from '../i18n';
import type { DiagramFormat, FileKind, Language, Theme, VerilatorResult } from '../types';

interface Props {
  language: Language;
  theme: Theme;
  folded: boolean;
  cursor?: { fileKind: FileKind; line: number };
  running: boolean;
  result?: VerilatorResult;
  onSmartConnect?: () => void;
  onFold: () => void;
  onLayout: () => void;
  searchOpen: boolean;
  minimapOpen: boolean;
  canExport: boolean;
  onSearch: () => void;
  onSyncDiff?: () => void;
  syncDiffOpen?: boolean;
  onMinimap: () => void;
  onExport: (format: DiagramFormat) => void;
  onExportReviewPack?: () => void;
  onVerilator?: () => void;
  onLanguage: (language: Language) => void;
  onTheme: (theme: Theme) => void;
  onOpenYaml?: () => void;
  children?: ReactNode;
}

export function TopToolbar(props: Props) {
  const { language, theme, folded, cursor, running, result } = props;
  const copy = strings(language);
  const elapsed = result?.walltimeMs === undefined ? '' : ` · ${result.walltimeMs}ms`;
  const verilator = result ? `Verilator ${result.passed ? 'PASS' : 'FAIL'}${elapsed}` : 'Verilator';
  const themeLabel = theme === 'light' ? copy.switchDark : copy.switchLight;
  const more = language === 'zh' ? '更多操作' : 'More actions';
  const menu = useRef<HTMLDetailsElement>(null);
  const toolbar = useRef<HTMLDivElement>(null);
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    const canvas = toolbar.current?.closest('.canvas-area');
    if (!canvas) return;
    const update = () => setNarrow(canvas.clientWidth > 0 && canvas.clientWidth < 1060);
    const observer = new ResizeObserver(update);
    update();
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);
  const secondaryActions = <>
    {props.onSyncDiff && <button type="button" aria-expanded={Boolean(props.syncDiffOpen)}
      onClick={props.onSyncDiff}>{copy.syncDiff}</button>}
    <button type="button" onClick={props.onLayout}><span aria-hidden="true">⊞</span> {copy.autoLayout}</button>
    {props.onVerilator && <button type="button" onClick={props.onVerilator} disabled={running} title={result?.message}
      data-result={result && (result.passed ? 'pass' : 'fail')}>
      <span aria-hidden="true">{result ? '▷' : '▶'}</span> {running ? copy.verilatorRunning : verilator}
    </button>}
    <button type="button" className="icon-tool" title={copy.minimap} aria-label={copy.minimap}
      aria-pressed={props.minimapOpen} onClick={props.onMinimap}><span aria-hidden="true">🗺</span></button>
    <button type="button" title={copy.exportSvg} aria-label={copy.exportSvg} disabled={!props.canExport}
      onClick={() => props.onExport('svg')}><span aria-hidden="true">⬇</span> SVG</button>
    <button type="button" title={copy.exportPng} aria-label={copy.exportPng} disabled={!props.canExport}
      onClick={() => props.onExport('png')}>PNG</button>
    {props.onExportReviewPack && <button type="button" title={copy.exportReviewPack} aria-label={copy.exportReviewPack}
      disabled={!props.canExport} onClick={props.onExportReviewPack}>
      <span aria-hidden="true">📋</span> {copy.reviewPack}
    </button>}
    {props.onOpenYaml && <button type="button" className="yaml-button" onClick={props.onOpenYaml}
      title={copy.openYaml} aria-label={copy.openYaml}><span aria-hidden="true">{'</>'}</span> YAML</button>}
    <button type="button" className="theme-toggle" title={themeLabel} aria-label={themeLabel}
      onClick={() => props.onTheme(theme === 'light' ? 'dark' : 'light')}>
      <span aria-hidden="true" data-current={theme === 'light'}>☀</span><span aria-hidden="true">/</span>
      <span aria-hidden="true" data-current={theme === 'dark'}>☾</span>
    </button>
    <button type="button" className="language-toggle" title={copy.language}
      aria-label={copy.language} onClick={() => props.onLanguage(language === 'en' ? 'zh' : 'en')}>
      <span data-current={language === 'en'}>EN</span><span aria-hidden="true">/</span><span data-current={language === 'zh'}>中文</span>
    </button>
  </>;
  return (
    <div className="toolbar-area" ref={toolbar}>
      <div className="canvas-controls">
        <div className="canvas-toolbar" role="toolbar" aria-label={copy.canvas}>
          {props.onSmartConnect && <button type="button" onClick={props.onSmartConnect}>
            <span aria-hidden="true">✨</span> {copy.smartConnect}
          </button>}
          <button type="button" aria-pressed={folded} onClick={props.onFold}><span aria-hidden="true">▤</span> {busToggleLabel(language, folded)}</button>
          <button type="button" className="icon-tool" title={copy.search} aria-label={copy.search}
            aria-pressed={props.searchOpen} onClick={props.onSearch}><span aria-hidden="true">🔍</span></button>
          {narrow ? <details ref={menu} className="toolbar-more" onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.stopPropagation();
              if (menu.current) menu.current.open = false;
              menu.current?.querySelector('summary')?.focus();
            }
          }}>
            <summary aria-label={more} title={more}>⋯</summary>
            <div className="toolbar-more-items" onClick={() => { if (menu.current) menu.current.open = false; }}>
              {secondaryActions}
            </div>
          </details> : <div className="toolbar-utilities">{secondaryActions}</div>}
        </div>
      </div>
      {props.children}
      {cursor && <span className="sync-pill" role="status">⇄ {copy.syncedLine(cursor.fileKind, cursor.line)}</span>}
    </div>
  );
}
