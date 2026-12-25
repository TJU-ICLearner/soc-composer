import { useEffect, useRef, useState } from 'react';
import { strings } from '../i18n';
import type { CanvasState, FileKind, Language } from '../types';
import type { PreviewHost } from './host';

function SourceText({ line }: { line: string }) {
  return line.split(/(\/\/.*|\b(?:module|endmodule|input|output|inout|wire|assign)\b|\b\d+'b[01xz]+\b)/i)
    .map((value, index) => index % 2 ? <span className="code-token" key={index}>{value}</span> : value);
}

export function CodePreview({ host, state, language, cursor, onCursor }: {
  host: PreviewHost;
  state: CanvasState;
  language: Language;
  cursor?: { fileKind: FileKind; line: number };
  onCursor: (fileKind: FileKind, line: number) => void;
}) {
  const copy = strings(language);
  const [file, setFile] = useState<FileKind | 'rtl'>('verilog');
  const [rtl, setRtl] = useState({ path: '', line: 0 });
  const activeRow = useRef<HTMLButtonElement>(null);
  useEffect(() => host.subscribeReveal((message) => {
    setFile(message.file);
    if (message.file === 'rtl') setRtl({ path: message.path ?? '', line: message.line });
  }), [host]);
  const line = file === 'rtl' ? rtl.line : file === cursor?.fileKind ? cursor.line : 0;
  useEffect(() => {
    activeRow.current?.scrollIntoView?.({ block: 'nearest' });
  }, [file, line]);
  const code = file === 'yaml' ? host.readYaml() : file === 'verilog' ? state.wrapperCode : host.readRtl(rtl.path);
  const path = file === 'yaml' ? state.yamlPath : file === 'verilog' ? state.wrapperPath : rtl.path;
  return (
    <aside className="code-panel" aria-label={path}>
      <div className="code-tabs">
        <button type="button" aria-pressed={file === 'yaml'} onClick={() => setFile('yaml')}>{copy.yaml}</button>
        <button type="button" aria-pressed={file === 'verilog'} onClick={() => setFile('verilog')}>{copy.wrapper}</button>
        {rtl.path && <button type="button" aria-pressed={file === 'rtl'} onClick={() => setFile('rtl')}>RTL</button>}
      </div>
      <p className="code-path">{path}</p>
      <div className="code-scroll">
        {code.split('\n').map((text, index) =>
          <button type="button" className="code-line" key={index} ref={index + 1 === line ? activeRow : undefined}
            aria-current={index + 1 === line ? 'location' : undefined}
            onClick={() => file === 'rtl' ? setRtl({ ...rtl, line: index + 1 }) : onCursor(file, index + 1)}>
            <span className="code-number">{index + 1}</span><code><SourceText line={text} /></code>
          </button>)}
      </div>
    </aside>
  );
}
