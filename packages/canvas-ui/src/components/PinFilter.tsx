import type { Language, PinFilterState } from '../types';

const labels = {
  en: { all: 'All', unconnected: 'Unconnected', issues: 'Errors/Warn', input: 'IN', output: 'OUT',
    search: 'Filter pin names', filter: 'Pin filter', hidden: 'Hidden pins', previous: 'Previous pins', next: 'Next pins' },
  zh: { all: '全部', unconnected: '未连接', issues: '错误/警告', input: 'IN', output: 'OUT',
    search: '按端口名筛选', filter: '端口筛选', hidden: '已隐藏端口', previous: '上一页端口', next: '下一页端口' },
};

export const hiddenPinsLabel = (language: Language) => labels[language].hidden;
const modes = ['all', 'unconnected', 'issues', 'input', 'output'] as const;

export function PinFilter({ language, filter, page, lastPage, count, onChange }: {
  language: Language; filter: PinFilterState; page: number; lastPage: number; count: number;
  onChange: (filter: PinFilterState) => void;
}) {
  const copy = labels[language];
  return <div className="pin-filter nodrag nopan" role="group" aria-label={copy.filter}>
    <div className="pin-filter-modes">{modes.map((mode) => <button key={mode} type="button"
      aria-pressed={filter.mode === mode} onClick={() => onChange({ ...filter, mode, page: 0 })}>{copy[mode]}</button>)}</div>
    <div className="pin-filter-query">
      <input type="search" aria-label={copy.search} placeholder={copy.search} value={filter.query}
        onChange={(event) => onChange({ ...filter, query: event.target.value, page: 0 })} />
      <button type="button" aria-label={copy.previous} disabled={page === 0}
        onClick={() => onChange({ ...filter, page: page - 1 })}>‹</button>
      <output>{count ? `${page + 1}/${lastPage + 1}` : '0'}</output>
      <button type="button" aria-label={copy.next} disabled={page === lastPage}
        onClick={() => onChange({ ...filter, page: page + 1 })}>›</button>
    </div>
  </div>;
}
