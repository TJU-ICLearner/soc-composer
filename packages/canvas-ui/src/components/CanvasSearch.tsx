import { useEffect, useId, useMemo, useState, type KeyboardEvent } from 'react';
import { strings } from '../i18n';
import { structuredMembers } from '../graph';
import type { CanvasEdge, CanvasNode, Language } from '../types';

interface Props {
  open: boolean;
  language: Language;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  onSelectNode: (nodeId: string, pinEndpoint?: string) => void;
  onSelectEdge: (edgeId: string, connId?: string) => void;
  onClose: () => void;
}

type Match = { id: string; label: string; detail: string } & (
  { category: 'IP'; nodeId: string; title: string; module: string } |
  { category: 'PIN' | 'TOP'; nodeId: string; endpoint: string } |
  { category: 'NET'; edgeId: string; connId?: string }
);

function indexCanvas(nodes: CanvasNode[], edges: CanvasEdge[]): Match[] {
  const entries: Match[] = [];
  const seenPins = new Set<string>();
  for (const node of nodes) {
    if (node.kind === 'ip') {
      entries.push({ id: `ip:${node.id}`, category: 'IP', label: node.id,
        detail: [node.title !== node.id ? node.title : '', node.subtitle].filter(Boolean).join(' · '),
        nodeId: node.id, title: node.title, module: node.subtitle });
    }
    for (const group of node.busGroups) {
      for (const pin of group.pins) {
        if (seenPins.has(pin.endpoint)) continue;
        seenPins.add(pin.endpoint);
        entries.push({ id: `pin:${pin.endpoint}`, category: node.kind === 'ip' ? 'PIN' : 'TOP', nodeId: node.id,
          label: pin.portName, detail: pin.endpoint, endpoint: pin.endpoint });
      }
    }
  }
  for (const edge of edges) {
    if (edge.concatTarget) continue;
    const label = (edge.isBus ? edge.label : edge.netName) || edge.label || edge.id;
    entries.push({ id: `net:${edge.id}`, category: 'NET', edgeId: edge.id, label,
      detail: [edge.netName, edge.label].find((value) => value && value !== label) ?? '' });
    if (edge.isBus) for (const member of structuredMembers(edge)) {
      entries.push({ id: `net:${edge.id}/${member.connId}`, category: 'NET', edgeId: edge.id, connId: member.connId,
        label: member.netName, detail: `${member.sourceEndpoint} → ${member.targetEndpoint}` });
    }
  }
  return entries;
}

function rank(field: string, query: string) {
  const value = field.toLowerCase();
  if (value === query) return 0;
  if (value.startsWith(query)) return 1;
  return value.includes(query) ? 2 : Infinity;
}

function matchRank(match: Match, query: string) {
  if (!query) return 0;
  const alternate = match.category === 'IP'
    ? Math.min(rank(match.title, query), rank(match.module, query))
    : rank(match.detail, query);
  return Math.min(rank(match.label, query) * 2, alternate * 2 + 1);
}

export function CanvasSearch({ open, ...props }: Props) {
  return open ? <SearchDialog {...props} /> : null;
}

function SearchDialog({ language, nodes, edges, onSelectNode, onSelectEdge, onClose }: Omit<Props, 'open'>) {
  const listId = useId();
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const entries = useMemo(() => indexCanvas(nodes, edges), [nodes, edges]);
  const term = query.trim().toLowerCase();
  const matches = useMemo(() => entries
    .map((match) => ({ match, score: matchRank(match, term) }))
    .filter(({ score }) => Number.isFinite(score))
    .sort((a, b) => a.score - b.score)
    .map(({ match }) => match), [entries, term]);
  const activeIndex = Math.min(index, matches.length - 1);
  const activeId = activeIndex >= 0 ? `${listId}-${activeIndex}` : undefined;
  const copy = strings(language);
  const placeholder = copy.searchPlaceholder;

  useEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView?.({ block: 'nearest' });
  }, [activeId]);

  function select(match: Match) {
    if (match.category === 'NET') match.connId ? onSelectEdge(match.edgeId, match.connId) : onSelectEdge(match.edgeId);
    else if (match.category === 'IP') onSelectNode(match.nodeId);
    else onSelectNode(match.nodeId, match.endpoint);
    onClose();
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.nativeEvent.isComposing) return;
    const { key } = event;
    if (!['ArrowDown', 'ArrowUp', 'Enter', 'Escape'].includes(key)) return;
    if (key !== 'Escape' && !(event.target instanceof HTMLInputElement)) return;
    event.preventDefault();
    event.stopPropagation();
    if (key === 'Escape') onClose();
    else if (key === 'Enter') {
      if (matches[activeIndex]) select(matches[activeIndex]);
    } else if (matches.length) {
      const step = key === 'ArrowDown' ? 1 : -1;
      setIndex((activeIndex + step + matches.length) % matches.length);
    }
  }

  return (
    <section role="dialog" aria-label={placeholder} className="mapping-popover canvas-search nodrag nopan"
      onKeyDown={onKeyDown}>
      <header>
        <input autoFocus type="text" role="combobox" aria-label={placeholder} aria-autocomplete="list"
          aria-controls={listId} aria-expanded={matches.length > 0} aria-activedescendant={activeId}
          placeholder={placeholder} autoComplete="off" spellCheck={false} value={query}
          onChange={(event) => { setQuery(event.target.value); setIndex(0); }} />
        <button type="button" className="popover-close" aria-label={copy.close} onClick={onClose}>×</button>
      </header>
      <ul role="listbox" id={listId} aria-label={placeholder}>
        {matches.map((match, i) => (
          <li key={match.id} id={`${listId}-${i}`} role="option" aria-selected={i === activeIndex}
            onMouseDown={(event) => event.preventDefault()} onClick={() => select(match)}
            style={{ cursor: 'pointer', display: 'flex', alignItems: 'baseline', gap: 8, padding: '6px 8px',
              borderRadius: 6, overflowWrap: 'anywhere', background: i === activeIndex ? 'var(--surface-raised)' : undefined }}>
            <span className="tie-width">{match.category}</span>
            <strong>{match.label}</strong>
            {match.detail && match.detail !== match.label && <small style={{ color: 'var(--muted)' }}>{match.detail}</small>}
          </li>
        ))}
      </ul>
      {!matches.length && <p role="status">{copy.searchEmpty}</p>}
    </section>
  );
}
