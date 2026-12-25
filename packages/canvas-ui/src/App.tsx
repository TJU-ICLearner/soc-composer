import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Background, ConnectionMode, getViewportForBounds, ReactFlow, ReactFlowProvider, useReactFlow,
  type Connection, type OnConnectEnd, type OnConnectStart, type OnNodesChange } from '@xyflow/react';
import type { HostBridge } from './bridge';
import { BoundaryPortNode, type BoundaryFlowNode } from './components/BoundaryPortNode';
import { BusEdge, type BusFlowEdge } from './components/BusEdge';
import { IpNode, type IpFlowNode } from './components/IpNode';
import { TopToolbar } from './components/TopToolbar';
import { WidthMappingPopover } from './components/WidthMappingPopover';
import { allGroups, connectionEndpoints, expandBundles, presentationState, syncIds } from './graph';
import { strings } from './i18n';
import { layoutCanvas, type CanvasLayout } from './layout/elkLayout';
import { nodeGeometry, visibleEdges, type Point } from './layout/geometry';
import { CodePreview } from './preview/CodePreview';
import type { CanvasEdge, CanvasMessage, CanvasNodeData, CanvasState, ConnectMessage, FileKind, Language,
  SourceLines, Theme, VerilatorResult, WidthMismatchPrompt } from './types';

const nodeTypes = { ipNode: IpNode, boundaryPort: BoundaryPortNode };
const edgeTypes = { bus: BusEdge };
const emptyLayout: CanvasLayout = { positions: {}, routes: {} };

type Cursor = { fileKind: FileKind; line: number };
type FlowNode = IpFlowNode | BoundaryFlowNode;
type PromotionDrag = { start: Point; source: Element; direction: 'INPUT' | 'OUTPUT'; endpoint: string };

function eventPoint(event: MouseEvent | TouchEvent): Point | undefined {
  const contact = 'changedTouches' in event ? event.changedTouches[0] : event;
  return contact && { x: contact.clientX, y: contact.clientY };
}

export function App({ bridge }: { bridge: HostBridge }) {
  return <ReactFlowProvider><Canvas bridge={bridge} /></ReactFlowProvider>;
}

function Canvas({ bridge }: { bridge: HostBridge }) {
  const [state, setState] = useState<CanvasState>();
  const [language, setLanguage] = useState<Language>('en');
  const [theme, setTheme] = useState<Theme>(() => document.body.matches('.vscode-light, .vscode-high-contrast-light') ? 'light' : 'dark');
  const [folded, setFolded] = useState(true);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [cursor, setCursor] = useState<Cursor>();
  const [prompt, setPrompt] = useState<WidthMismatchPrompt>();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<VerilatorResult>();
  const [layout, setLayout] = useState(emptyLayout);
  const [moved, setMoved] = useState<Record<string, Point>>({});
  const [layoutRequest, setLayoutRequest] = useState(0);
  const [selected, setSelected] = useState<string>();
  const [menu, setMenu] = useState<{ edge: CanvasEdge; x: number; y: number }>();
  const root = useRef<HTMLElement>(null);
  const project = useRef('');
  const requestedFit = useRef(true);
  const requestedAnchor = useRef<{ id: string; point: Point } | undefined>(undefined);
  const pointer = useRef<Point | undefined>(undefined);
  const promotionDrag = useRef<PromotionDrag | undefined>(undefined);
  const drops = useRef(new Map<string, Point>());
  const flow = useReactFlow<FlowNode, BusFlowEdge>();
  const copy = strings(language);

  useEffect(() => {
    const receive = (message: CanvasMessage) => {
      switch (message.type) {
        case 'state': {
          const snapshot = presentationState(message.state);
          if (project.current !== snapshot.yamlPath) {
            project.current = snapshot.yamlPath;
            setOpen(message.bundleBuses === false ? allGroups(snapshot.nodes) : new Set());
            setCursor(undefined);
            setPrompt(undefined);
            setResult(undefined);
            setRunning(false);
            setSelected(undefined);
            drops.current.clear();
            promotionDrag.current = undefined;
            requestedFit.current = true;
          }
          setState(snapshot);
          if (message.language) setLanguage(message.language);
          if (message.theme) setTheme(message.theme);
          if (message.bundleBuses !== undefined) setFolded(message.bundleBuses);
          break;
        }
        case 'cursorChanged': setCursor({ fileKind: message.fileKind, line: message.line }); break;
        case 'languageChanged': setLanguage(message.language); break;
        case 'themeChanged': setTheme(message.theme); break;
        case 'verilatorResult': setRunning(false); setResult(message); break;
        case 'widthMismatch': {
          const key = JSON.stringify([message.prompt.source, message.prompt.target]);
          const drop = drops.current.get(key);
          drops.current.delete(key);
          const bounds = root.current?.getBoundingClientRect();
          const x = message.prompt.screenX || message.prompt.screenY ? message.prompt.screenX : drop?.x;
          const y = message.prompt.screenX || message.prompt.screenY ? message.prompt.screenY : drop?.y;
          setPrompt({ ...message.prompt, screenX: x === undefined ? (bounds?.width ?? 0) / 2 : x - (bounds?.left ?? 0),
            screenY: y === undefined ? (bounds?.height ?? 0) / 2 : y - (bounds?.top ?? 0) });
          break;
        }
      }
    };
    const unsubscribe = bridge.subscribe(receive);
    bridge.post({ type: 'ready' });
    return unsubscribe;
  }, [bridge]);

  useEffect(() => { document.documentElement.lang = language === 'zh' ? 'zh-Hans' : 'en'; }, [language]);

  const displayedEdges = useMemo(() => {
    if (!state) return [];
    return visibleEdges(state.nodes, expandBundles(state, state.edges, open), open);
  }, [state, open]);
  const layoutInput = useMemo(() => JSON.stringify([
    state?.yamlPath,
    state?.nodes.map((node) => [node.id, node.kind, nodeGeometry(node, open)]),
    displayedEdges.map((edge) => [edge.id, edge.sourceNode, edge.sourceHandle, edge.targetNode, edge.targetHandle]),
  ]), [state, displayedEdges, open]);
  const layoutSources = useRef({ state, displayedEdges, open });
  layoutSources.current = { state, displayedEdges, open };

  useEffect(() => {
    const input = layoutSources.current;
    if (!input.state?.nodes.length) return;
    let current = true;
    void layoutCanvas(input.state.nodes, input.displayedEdges, input.open).then((next) => {
      if (!current) return;
      const anchor = requestedAnchor.current;
      const position = anchor && next.positions[anchor.id];
      if (position && anchor) {
        const dx = anchor.point.x - position.x;
        const dy = anchor.point.y - position.y;
        const translate = (point: Point) => ({ x: point.x + dx, y: point.y + dy });
        next.positions = Object.fromEntries(Object.entries(next.positions).map(([id, point]) => [id, translate(point)]));
        next.routes = Object.fromEntries(Object.entries(next.routes).map(([id, path]) => [id, path.map(translate)]));
      }
      requestedAnchor.current = undefined;
      setMoved({});
      setLayout(next);
    });
    return () => { current = false; };
  }, [layoutInput, layoutRequest]);

  useEffect(() => {
    const container = root.current;
    if (!requestedFit.current || !container || !Object.keys(layout.positions).length) return;
    const frame = requestAnimationFrame(() => {
      const rectangles = (layoutSources.current.state?.nodes ?? []).flatMap((node) => {
        const point = layout.positions[node.id];
        return point ? [{ ...point, ...nodeGeometry(node, layoutSources.current.open) }] : [];
      });
      if (!rectangles.length || !container.clientWidth || !container.clientHeight) return;
      const routePoints = Object.values(layout.routes).flat();
      const x = Math.min(...rectangles.map((box) => box.x), ...routePoints.map((pt) => pt.x - 16));
      const y = Math.min(...rectangles.map((box) => box.y), ...routePoints.map((pt) => pt.y - 16));
      const right = Math.max(...rectangles.map((box) => box.x + box.width), ...routePoints.map((pt) => pt.x + 16));
      const bottom = Math.max(...rectangles.map((box) => box.y + box.height), ...routePoints.map((pt) => pt.y + 16));
      const viewport = getViewportForBounds({ x, y, width: right - x, height: bottom - y }, container.clientWidth, container.clientHeight,
        0.18, 1, { top: '108px', bottom: '28px', left: '28px', right: '32px' });
      requestedFit.current = false;
      void flow.setViewport(viewport);
    });
    return () => cancelAnimationFrame(frame);
  }, [layout, flow]);

  const reveal = useCallback((source: SourceLines) => {
    if (source.verilogLine) {
      bridge.post({ type: 'revealSource', file: 'verilog', line: source.verilogLine });
    } else if (source.yamlLine) {
      bridge.post({ type: 'revealSource', file: 'yaml', line: source.yamlLine });
    }
  }, [bridge]);

  const promote = (endpoint: string) => bridge.post({ type: 'promoteToTop', endpoint });

  const activeIds = useMemo(() => syncIds(state, cursor), [state, cursor]);
  const nodes = (state?.nodes ?? []).flatMap<FlowNode>((card) => {
    const position = moved[card.id] ?? layout.positions[card.id];
    if (!position) return [];
    const node = { id: card.id, position, selectable: false };
    const data: CanvasNodeData = {
      card, open, synced: activeIds, language, onReveal: reveal,
      onToggle: (key, id) => {
        requestedAnchor.current = { id, point: position };
        setOpen((previous) => {
          const next = new Set(previous);
          if (next.has(key)) next.delete(key);
          else next.add(key);
          return next;
        });
      },
    };
    if (card.kind === 'ip') return [{
      ...node, type: 'ipNode', dragHandle: '.ip-header', data: {
        ...data, onPromote: promote,
        onRevealRtl: (path, line) => bridge.post({ type: 'revealSource', file: 'rtl', path, line }),
      },
    }];
    return [{
      ...node, type: 'boundaryPort', dragHandle: '.boundary-header', data: {
        ...data, card: { ...card, kind: card.kind },
        onRename: (oldName, newName) => bridge.post({ type: 'renameTopPort', oldName, newName }),
        onRemove: (portName) => bridge.post({ type: 'removeTopPort', portName }),
      },
    }];
  });
  const positioned = new Set(nodes.map((node) => node.id));
  const linkedLine = cursor?.fileKind === 'verilog' ? 'verilogLine' : 'yamlLine';
  const matchingOrigins = new Set(displayedEdges.filter((edge) =>
    activeIds.has(edge.id) || edge[linkedLine] === cursor?.line).map((edge) => edge.originId));
  const edges: BusFlowEdge[] = displayedEdges.filter((edge) => positioned.has(edge.sourceNode) && positioned.has(edge.targetNode))
    .map((edge) => ({
      id: edge.id, source: edge.sourceNode, sourceHandle: edge.sourceHandle, target: edge.targetNode, targetHandle: edge.targetHandle,
      type: 'bus', selected: selected === edge.id, ariaLabel: `${edge.sourceEndpoint} → ${edge.targetEndpoint}`,
      data: {
        wire: edge,
        protocol: edge.protocol,
        active: activeIds.has(edge.id) || edge[linkedLine] === cursor?.line ||
          Boolean(edge.originId && activeIds.has(edge.originId) && !matchingOrigins.has(edge.originId)),
        route: moved[edge.sourceNode] || moved[edge.targetNode] ? undefined : layout.routes[edge.id],
      },
    }));

  const onNodesChange: OnNodesChange<FlowNode> = (changes) => {
    const positions = changes.flatMap((change) => change.type === 'position' && change.position
      ? [[change.id, change.position] as const] : []);
    if (positions.length) setMoved((previous) => ({ ...previous, ...Object.fromEntries(positions) }));
  };

  const onConnectStart: OnConnectStart = (event, { nodeId, handleId }) => {
    promotionDrag.current = undefined;
    const card = state?.nodes.find((node) => node.id === nodeId && node.kind === 'ip');
    const pin = card?.busGroups.flatMap((group) => group.pins).find((item) => item.endpoint === handleId);
    if (!pin || pin.connected || pin.direction === 'INOUT') return;
    const start = eventPoint(event);
    const source = event.target instanceof Element ? event.target.closest('.react-flow__node') : null;
    if (start && source) promotionDrag.current = { start, source, endpoint: pin.endpoint, direction: pin.direction };
  };

  const onConnectEnd: OnConnectEnd = (event, connection) => {
    const drag = promotionDrag.current;
    promotionDrag.current = undefined;
    const container = root.current;
    if (!drag || !container || connection.isValid || connection.toHandle || !drag.source.isConnected) return;
    const end = eventPoint(event);
    if (!end || !container.ownerDocument.elementFromPoint(end.x, end.y)?.classList.contains('react-flow__pane')) return;
    const bounds = container.getBoundingClientRect();
    const source = drag.source.getBoundingClientRect();
    const edgeZone = Math.min(72, bounds.width * 0.12);
    if (end.x < bounds.left || end.x > bounds.right || end.y < bounds.top || end.y > bounds.bottom) return;
    const towardInput = drag.direction === 'INPUT' && end.x <= bounds.left + edgeZone &&
      drag.start.x - end.x >= 36 && end.x <= source.left - 18;
    const towardOutput = drag.direction === 'OUTPUT' && end.x >= bounds.right - edgeZone &&
      end.x - drag.start.x >= 36 && end.x >= source.right + 18;
    if (towardInput || towardOutput) promote(drag.endpoint);
  };

  function connect(connection: Connection) {
    if (!state) return;
    const endpoints = connectionEndpoints(state.nodes, connection);
    if (!endpoints) return;
    const key = JSON.stringify([endpoints.source, endpoints.target]);
    if (pointer.current) {
      if (drops.current.size >= 16) drops.current.clear();
      drops.current.set(key, pointer.current);
    }
    bridge.post({ type: 'connect', ...endpoints });
  }

  function applyMapping(fields: Pick<ConnectMessage, 'widthMapping' | 'msb' | 'lsb' | 'customPad'>) {
    if (!prompt) return;
    setPrompt(undefined);
    bridge.post({ type: 'connect', source: prompt.source, target: prompt.target, ...fields });
  }

  function disconnect(edge: CanvasEdge) {
    setMenu(undefined);
    setSelected(undefined);
    if (edge.connIds.length) bridge.post({ type: 'disconnect', connIds: edge.connIds });
    else bridge.post({ type: 'disconnect', endpoint: edge.targetEndpoint });
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape') { setMenu(undefined); setPrompt(undefined); setSelected(undefined); }
    if ((event.key !== 'Delete' && event.key !== 'Backspace') || prompt ||
      (event.target instanceof HTMLElement && event.target.closest('input, textarea, [contenteditable]'))) return;
    const edge = displayedEdges.find((wire) => wire.id === selected);
    if (edge) { event.preventDefault(); disconnect(edge); }
  }

  return (
    <div className="stitch-workbench" data-theme={theme} data-preview={Boolean(bridge.preview)}>
      <main className="canvas-area" aria-label={copy.canvas} ref={root} onKeyDown={onKeyDown}
        onPointerUpCapture={(event) => { pointer.current = { x: event.clientX, y: event.clientY }; }}>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} colorMode={theme}
          onNodesChange={onNodesChange} onConnect={connect} onConnectStart={onConnectStart} onConnectEnd={onConnectEnd}
          nodesFocusable={false} deleteKeyCode={null}
          connectionMode={ConnectionMode.Loose} minZoom={0.18} maxZoom={2.25}
          isValidConnection={(connection) => Boolean(state && connectionEndpoints(state.nodes, connection))}
          onPaneClick={() => { setMenu(undefined); setSelected(undefined); }}
          onEdgeClick={(_, edge) => {
            setSelected(edge.id);
            setMenu(undefined);
            if (edge.data) reveal(edge.data.wire);
          }}
          onEdgeContextMenu={(event, edge) => {
            event.preventDefault();
            if (!edge.data || !root.current) return;
            const bounds = root.current.getBoundingClientRect();
            setSelected(edge.id);
            setMenu({ edge: edge.data.wire, x: Math.max(8, Math.min(event.clientX - bounds.left, bounds.width - 130)),
              y: Math.max(8, Math.min(event.clientY - bounds.top, bounds.height - 44)) });
          }}>
          <Background gap={22} size={1.25} color="var(--grid)" bgColor="var(--canvas-bg)" />
        </ReactFlow>
        <TopToolbar language={language} theme={theme} folded={folded} cursor={cursor} running={running} result={result}
          onSmartConnect={() => bridge.post({ type: 'smartConnect' })}
          onFold={() => {
            if (!state) return;
            setFolded(!folded);
            setOpen(folded ? allGroups(state.nodes) : new Set());
            requestedFit.current = true;
            setLayoutRequest((value) => value + 1);
            bridge.post({ type: 'toggleBundle', bundleBuses: !folded });
          }}
          onLayout={() => {
            requestedAnchor.current = undefined;
            requestedFit.current = true;
            setLayoutRequest((value) => value + 1);
          }}
          onVerilator={() => { setRunning(true); setResult(undefined); bridge.post({ type: 'runVerilator' }); }}
          onTheme={(next) => { setTheme(next); bridge.post({ type: 'toggleTheme', theme: next }); }}
          onOpenYaml={() => bridge.post({ type: 'openYaml' })}
          onLanguage={(next) => { setLanguage(next); bridge.post({ type: 'toggleLanguage', language: next }); }} />
        {(!state || !state.nodes.length) && <p className="canvas-empty">{state ? copy.empty : copy.waiting}</p>}
        {menu && <button type="button" autoFocus className="edge-menu" style={{ left: menu.x, top: menu.y }}
          onClick={() => disconnect(menu.edge)}>{copy.disconnect}</button>}
        {prompt && <WidthMappingPopover key={`${prompt.source}/${prompt.target}`} prompt={prompt} language={language}
          onClose={() => setPrompt(undefined)} onApply={applyMapping} />}
      </main>
      {bridge.preview && state && <CodePreview host={bridge.preview} state={state} language={language}
        cursor={cursor} onCursor={(fileKind, line) => setCursor({ fileKind, line })} />}
    </div>
  );
}
