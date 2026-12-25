import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Background, ConnectionMode, getViewportForBounds, ReactFlow, ReactFlowProvider, useReactFlow,
  type Connection, type OnConnectEnd, type OnConnectStart, type OnNodesChange } from '@xyflow/react';
import type { HostBridge } from './bridge';
import { BreadcrumbBar } from './components/BreadcrumbBar';
import { BoundaryPortNode, type BoundaryFlowNode } from './components/BoundaryPortNode';
import { BusEdge, SignalMarkers, type BusFlowEdge } from './components/BusEdge';
import { IpNode, type IpFlowNode } from './components/IpNode';
import { SignalLegend } from './components/SignalLegend';
import { SmartConnectBanner } from './components/SmartConnectBanner';
import { TieOffPopover, type TieOffPrompt } from './components/TieOffPopover';
import { TopToolbar } from './components/TopToolbar';
import { WidthMappingPopover } from './components/WidthMappingPopover';
import { allGroups, classifyEdges, connectionEndpoints, expandBundles, presentationState, syncIds } from './graph';
import { strings } from './i18n';
import { layoutCanvas, type CanvasLayout } from './layout/elkLayout';
import { nodeGeometry, visibleEdges, type Point } from './layout/geometry';
import { CodePreview } from './preview/CodePreview';
import type { CanvasEdge, CanvasMessage, CanvasNodeData, CanvasState, ConnectMessage, FileKind, Language, PinPort,
  SignalKind, SourceLines, Theme, VerilatorResult, WidthMismatchPrompt } from './types';

const nodeTypes = { ipNode: IpNode, boundaryPort: BoundaryPortNode };
const edgeTypes = { bus: BusEdge };
const emptyLayout: CanvasLayout = { positions: {}, routes: {} };
const minZoom = 0.05;
const textEntry = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

type Cursor = { fileKind: FileKind; line: number };
type FlowNode = IpFlowNode | BoundaryFlowNode;
type PromotionDrag = { start: Point; source: Element; direction: 'INPUT' | 'OUTPUT'; endpoint: string };
type SmartConnectResult = Extract<CanvasMessage, { type: 'smartConnectResult' }>;

function eventPoint(event: MouseEvent | TouchEvent): Point | undefined {
  const contact = 'changedTouches' in event ? event.changedTouches[0] : event;
  return contact && { x: contact.clientX, y: contact.clientY };
}

function projectKey(state: CanvasState) {
  return JSON.stringify([state.yamlPath, state.hierarchyContext?.breadcrumb.map(({ instance, module }) => [instance, module])]);
}

function canvasAnchor(container: HTMLElement | null, point?: Point) {
  const bounds = container?.getBoundingClientRect();
  return point ? { screenX: point.x - (bounds?.left ?? 0), screenY: point.y - (bounds?.top ?? 0) } :
    { screenX: (bounds?.width ?? 0) / 2, screenY: (bounds?.height ?? 0) / 2 };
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
  const [tiePrompt, setTiePrompt] = useState<TieOffPrompt>();
  const [smartConnectResult, setSmartConnectResult] = useState<SmartConnectResult>();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<VerilatorResult>();
  const [layout, setLayout] = useState(emptyLayout);
  const [moved, setMoved] = useState<Record<string, Point>>({});
  const [layoutRequest, setLayoutRequest] = useState(0);
  const [selected, setSelected] = useState<string>();
  const [menu, setMenu] = useState<{ edge: CanvasEdge; x: number; y: number }>();
  const [activeSignalFilter, setActiveSignalFilter] = useState<SignalKind | null>(null);
  const root = useRef<HTMLElement>(null);
  const overlays = useRef<HTMLDivElement>(null);
  const project = useRef('');
  const readOnlySnapshot = useRef(false);
  const requestedFit = useRef(true);
  const autoFrame = useRef(true);
  const requestedAnchor = useRef<{ id: string; point: Point } | undefined>(undefined);
  const pointer = useRef<Point | undefined>(undefined);
  const promotionDrag = useRef<PromotionDrag | undefined>(undefined);
  const drops = useRef(new Map<string, Point>());
  const flow = useReactFlow<FlowNode, BusFlowEdge>();
  const copy = strings(language);
  const markerPrefix = useId();
  const hierarchy = state?.hierarchyContext;
  const readOnly = hierarchy?.mode === 'readonly_rtl';
  const parentDepth = (hierarchy?.breadcrumb.length ?? 0) - 2;
  const hasSmartConnectBanner = !readOnly && Boolean(smartConnectResult?.widthMismatches.length);

  const openMapping = useCallback((details: Omit<WidthMismatchPrompt, 'screenX' | 'screenY'>, point?: Point) => {
    setMenu(undefined);
    setTiePrompt(undefined);
    setPrompt({ ...details, ...canvasAnchor(root.current, point) });
  }, []);

  useEffect(() => {
    const receive = (message: CanvasMessage) => {
      switch (message.type) {
        case 'state': {
          const snapshot = presentationState(message.state);
          const nextProject = projectKey(snapshot);
          const changedProject = project.current !== nextProject;
          readOnlySnapshot.current = snapshot.hierarchyContext?.mode === 'readonly_rtl';
          if (changedProject) {
            project.current = nextProject;
            setOpen(message.bundleBuses === false ? allGroups(snapshot.nodes) : new Set());
            setCursor(undefined);
            setResult(undefined);
            setRunning(false);
            setSelected(undefined);
            setLayout(emptyLayout);
            setMoved({});
            setActiveSignalFilter(null);
            requestedAnchor.current = undefined;
            requestedFit.current = true;
          }
          if (changedProject || readOnlySnapshot.current) {
            setMenu(undefined);
            setPrompt(undefined);
            setTiePrompt(undefined);
            setSmartConnectResult(undefined);
            drops.current.clear();
            promotionDrag.current = undefined;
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
        case 'smartConnectResult':
          if (!readOnlySnapshot.current) setSmartConnectResult(message);
          break;
        case 'widthMismatch': {
          if (readOnlySnapshot.current) break;
          const { screenX, screenY, ...details } = message.prompt;
          const key = JSON.stringify([details.source, details.target]);
          const drop = drops.current.get(key);
          drops.current.delete(key);
          openMapping(details, screenX || screenY ? { x: screenX, y: screenY } : drop);
          break;
        }
      }
    };
    const unsubscribe = bridge.subscribe(receive);
    bridge.post({ type: 'ready' });
    return unsubscribe;
  }, [bridge, openMapping]);

  useEffect(() => { document.documentElement.lang = language === 'zh' ? 'zh-Hans' : 'en'; }, [language]);

  const displayedEdges = useMemo(() => {
    if (!state) return [];
    return classifyEdges(state.nodes, visibleEdges(state.nodes, expandBundles(state, state.edges, open), open));
  }, [state, open]);
  const signalCounts = useMemo(() => {
    const counts = new Map<SignalKind, number>();
    for (const { signalKind } of displayedEdges) counts.set(signalKind, (counts.get(signalKind) ?? 0) + 1);
    return counts;
  }, [displayedEdges]);
  const hasLegend = signalCounts.size > 0;
  useEffect(() => {
    if (activeSignalFilter && !signalCounts.has(activeSignalFilter)) setActiveSignalFilter(null);
  }, [activeSignalFilter, signalCounts]);

  const layoutInput = useMemo(() => JSON.stringify([
    state && projectKey(state),
    state?.nodes.map((node) => [node.id, node.kind, nodeGeometry(node, open)]),
    displayedEdges.map((edge) => [edge.id, edge.sourceNode, edge.sourceHandle, edge.targetNode, edge.targetHandle]),
  ]), [state, displayedEdges, open]);
  const layoutSources = useRef({ state, displayedEdges, open, layout, moved });
  layoutSources.current = { state, displayedEdges, open, layout, moved };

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

  const fitBounds = useCallback(() => {
    const container = root.current;
    if (!container?.clientWidth || !container.clientHeight) return false;
    const { state, open, layout, moved, displayedEdges } = layoutSources.current;
    const rectangles = (state?.nodes ?? []).flatMap((node) => {
      const point = moved[node.id] ?? layout.positions[node.id];
      if (!point) return [];
      const { width, height, stubClearance } = nodeGeometry(node, open);
      return [{ x: point.x - stubClearance.left, y: point.y, width: width + stubClearance.left + stubClearance.right, height }];
    });
    if (!rectangles.length) return false;
    const routePoints = displayedEdges.flatMap((edge) => moved[edge.sourceNode] || moved[edge.targetNode] ? [] : layout.routes[edge.id] ?? []);
    const x = Math.min(...rectangles.map((box) => box.x), ...routePoints.map((pt) => pt.x - 28));
    const y = Math.min(...rectangles.map((box) => box.y), ...routePoints.map((pt) => pt.y - 16));
    const right = Math.max(...rectangles.map((box) => box.x + box.width), ...routePoints.map((pt) => pt.x + 28));
    const bottom = Math.max(...rectangles.map((box) => box.y + box.height), ...routePoints.map((pt) => pt.y + 16));

    const frame = container.getBoundingClientRect();
    const toolbar = overlays.current?.querySelector('.toolbar-area')?.getBoundingClientRect();
    const legend = overlays.current?.querySelector('.signal-legend')?.getBoundingClientRect();
    const banner = container.querySelector('.smart-connect-banner')?.getBoundingClientRect();
    const margin = 18;
    const toolbarBottom = (toolbar?.bottom ?? frame.top) - frame.top + margin;
    const belowLegend = (legend?.bottom ?? frame.top) - frame.top + margin;
    const regions = [{ top: Math.max(toolbarBottom, belowLegend), right: container.clientWidth - margin }];
    if (legend) regions.push({ top: toolbarBottom, right: legend.left - frame.left - margin });
    const candidates = regions.flatMap((area) => {
      const width = area.right - margin;
      const height = (banner ? banner.top - frame.top : container.clientHeight) - area.top - margin;
      if (width <= 0 || height <= 0) return [];
      const viewport = getViewportForBounds({ x, y, width: right - x, height: bottom - y }, width, height, minZoom, 1, 0);
      return [{ ...viewport, x: viewport.x + margin, y: viewport.y + area.top }];
    });
    const viewport = candidates.sort((a, b) => b.zoom - a.zoom)[0];
    if (!viewport) return false;
    void flow.setViewport(viewport);
    return true;
  }, [flow]);

  useEffect(() => {
    if (!requestedFit.current || !Object.keys(layout.positions).length) return;
    const frame = requestAnimationFrame(() => {
      if (fitBounds()) { requestedFit.current = false; autoFrame.current = true; }
    });
    return () => cancelAnimationFrame(frame);
  }, [layout, fitBounds]);

  useEffect(() => {
    if (!root.current || !overlays.current) return;
    const observer = new ResizeObserver(() => {
      if (autoFrame.current && fitBounds()) requestedFit.current = false;
    });
    observer.observe(root.current);
    overlays.current.querySelectorAll('.toolbar-area, .signal-legend').forEach((element) => observer.observe(element));
    const banner = root.current.querySelector('.smart-connect-banner');
    if (banner) observer.observe(banner);
    return () => observer.disconnect();
  }, [hasLegend, hasSmartConnectBanner, fitBounds]);

  const navigateBreadcrumb = useCallback((depth: number) => bridge.post({ type: 'navigateBreadcrumb', depth }), [bridge]);
  useEffect(() => {
    if (parentDepth < 0) return;
    function onBack(event: globalThis.KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || prompt || tiePrompt || menu ||
        (event.key !== 'Escape' && !(event.altKey && event.key === 'ArrowLeft'))) return;
      const document = root.current?.ownerDocument;
      if (document?.activeElement?.closest(textEntry) || (event.target instanceof Element && event.target.closest(textEntry))) return;
      event.preventDefault();
      navigateBreadcrumb(parentDepth);
    }
    window.addEventListener('keydown', onBack);
    return () => window.removeEventListener('keydown', onBack);
  }, [menu, navigateBreadcrumb, parentDepth, prompt, tiePrompt]);

  const reveal = useCallback((source: SourceLines) => {
    if (source.verilogLine) {
      bridge.post({ type: 'revealSource', file: 'verilog', line: source.verilogLine });
    } else if (source.yamlLine) {
      bridge.post({ type: 'revealSource', file: 'yaml', line: source.yamlLine });
    }
  }, [bridge]);

  const promote = (endpoint: string) => bridge.post({ type: 'promoteToTop', endpoint });

  function editTieOff(pin: PinPort, x: number, y: number) {
    if (readOnly) return;
    const { endpoint, portName, width, tieOff } = pin;
    setMenu(undefined);
    setPrompt(undefined);
    setTiePrompt({ endpoint, portName, width, tieOff, ...canvasAnchor(root.current, { x, y }) });
  }

  function editMapping(wire: CanvasEdge, x: number, y: number) {
    const { sourceEndpoint, targetEndpoint, sourceWidth, targetWidth, allowedMappings } = wire;
    if (readOnly || sourceWidth == null || targetWidth == null || !allowedMappings?.length) return;
    openMapping({ source: sourceEndpoint, target: targetEndpoint, sourceWidth, targetWidth, allowedMappings,
      initialMapping: wire.widthMapping, initialMsb: wire.mappingMsb, initialLsb: wire.mappingLsb,
      initialPad: wire.mappingCustom, replaceExisting: true }, x || y ? { x, y } : undefined);
  }

  const activeIds = useMemo(() => syncIds(state, cursor), [state, cursor]);
  const nodes = (state?.nodes ?? []).flatMap<FlowNode>((card) => {
    const position = moved[card.id] ?? layout.positions[card.id];
    if (!position) return [];
    const node = { id: card.id, position, selectable: false };
    const data: CanvasNodeData = {
      card, open, synced: activeIds, language, readOnly, onReveal: reveal,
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
        ...data, onPromote: promote, onEditTieOff: editTieOff,
        onSetFloating: (endpoint, floating) => bridge.post({ type: 'setFloating', endpoint, floating }),
        onDrillDown: (instance, module) => bridge.post({ type: 'drillDown', instance, module }),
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
        wire: edge, activeSignalFilter, markerPrefix, language, readOnly, onEditMapping: editMapping,
        protocol: edge.protocol,
        active: activeIds.has(edge.id) || edge[linkedLine] === cursor?.line ||
          Boolean(edge.originId && activeIds.has(edge.originId) && !matchingOrigins.has(edge.originId)),
        route: moved[edge.sourceNode] || moved[edge.targetNode] ? undefined : layout.routes[edge.id],
      },
    }));

  const onNodesChange: OnNodesChange<FlowNode> = (changes) => {
    const positions = changes.flatMap((change) => change.type === 'position' && change.position
      ? [[change.id, change.position] as const] : []);
    if (positions.length) {
      autoFrame.current = false;
      setMoved((previous) => ({ ...previous, ...Object.fromEntries(positions) }));
    }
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
    if (!state || readOnly) return;
    const endpoints = connectionEndpoints(state.nodes, connection);
    if (!endpoints) return;
    const key = JSON.stringify([endpoints.source, endpoints.target]);
    if (pointer.current) {
      if (drops.current.size >= 16) drops.current.clear();
      drops.current.set(key, pointer.current);
    }
    bridge.post({ type: 'connect', ...endpoints });
  }

  function applyMapping(fields: Pick<ConnectMessage, 'widthMapping' | 'msb' | 'lsb' | 'customPad' | 'replaceExisting'>) {
    if (!prompt || readOnly) return;
    setPrompt(undefined);
    setSmartConnectResult((previous) => previous && { ...previous, widthMismatches: previous.widthMismatches.filter(
      ({ source, target }) => source !== prompt.source || target !== prompt.target,
    ) });
    bridge.post({ type: 'connect', source: prompt.source, target: prompt.target, ...fields });
  }

  function disconnect(edge: CanvasEdge) {
    if (readOnly) return;
    setMenu(undefined);
    setSelected(undefined);
    if (edge.connIds.length) bridge.post({ type: 'disconnect', connIds: edge.connIds });
    else bridge.post({ type: 'disconnect', endpoint: edge.targetEndpoint });
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      if (menu || prompt || tiePrompt) event.preventDefault();
      setMenu(undefined); setPrompt(undefined); setTiePrompt(undefined); setSelected(undefined);
    }
    if (readOnly || (event.key !== 'Delete' && event.key !== 'Backspace') || prompt || tiePrompt ||
      (event.target instanceof Element && event.target.closest(textEntry))) return;
    const edge = displayedEdges.find((wire) => wire.id === selected);
    if (edge) { event.preventDefault(); disconnect(edge); }
  }

  return (
    <div className="stitch-workbench" data-theme={theme} data-preview={Boolean(bridge.preview)}>
      <main className="canvas-area" aria-label={copy.canvas} ref={root} onKeyDown={onKeyDown}
        onPointerUpCapture={(event) => { pointer.current = { x: event.clientX, y: event.clientY }; }}>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} colorMode={theme}
          onNodesChange={onNodesChange} onConnect={readOnly ? undefined : connect}
          onConnectStart={readOnly ? undefined : onConnectStart} onConnectEnd={readOnly ? undefined : onConnectEnd}
          onMoveStart={(event) => { if (event) autoFrame.current = false; }}
          nodesConnectable={!readOnly} nodesFocusable={false} deleteKeyCode={null}
          connectionMode={ConnectionMode.Loose} minZoom={minZoom} maxZoom={2.25}
          isValidConnection={(connection) => Boolean(!readOnly && state && connectionEndpoints(state.nodes, connection))}
          onPaneClick={() => { setMenu(undefined); setSelected(undefined); }}
          onEdgeClick={(_, edge) => {
            setSelected(edge.id);
            setMenu(undefined);
            if (edge.data) reveal(edge.data.wire);
          }}
          onEdgeContextMenu={(event, edge) => {
            event.preventDefault();
            if (readOnly || !edge.data || !root.current) return;
            const bounds = root.current.getBoundingClientRect();
            setSelected(edge.id);
            setMenu({ edge: edge.data.wire, x: Math.max(8, Math.min(event.clientX - bounds.left, bounds.width - 130)),
              y: Math.max(8, Math.min(event.clientY - bounds.top, bounds.height - 44)) });
          }}>
          <Background gap={22} size={1.25} color="var(--grid)" bgColor="var(--canvas-bg)" />
          <SignalMarkers prefix={markerPrefix} />
        </ReactFlow>
        <div className="canvas-overlays" ref={overlays} data-has-legend={hasLegend}>
          <TopToolbar language={language} theme={theme} folded={folded} cursor={cursor} running={running} result={result}
            onSmartConnect={readOnly ? undefined : () => bridge.post({ type: 'smartConnect' })}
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
            onVerilator={readOnly ? undefined : () => { setRunning(true); setResult(undefined); bridge.post({ type: 'runVerilator' }); }}
            onTheme={(next) => { setTheme(next); bridge.post({ type: 'toggleTheme', theme: next }); }}
            onOpenYaml={readOnly ? undefined : () => bridge.post({ type: 'openYaml' })}
            onLanguage={(next) => { setLanguage(next); bridge.post({ type: 'toggleLanguage', language: next }); }}>
            {hierarchy && <BreadcrumbBar context={hierarchy} language={language} onNavigate={navigateBreadcrumb}
              onPromote={() => bridge.post({ type: 'promoteSubProject' })} />}
          </TopToolbar>
          {hasLegend && <SignalLegend counts={signalCounts} language={language} activeFilter={activeSignalFilter}
            onFilter={setActiveSignalFilter} markerPrefix={markerPrefix} />}
        </div>
        {(!state || !state.nodes.length) && <p className="canvas-empty">{state ? copy.empty : copy.waiting}</p>}
        {!readOnly && menu && <button type="button" autoFocus className="edge-menu" style={{ left: menu.x, top: menu.y }}
          onClick={() => disconnect(menu.edge)}>{copy.disconnect}</button>}
        {!readOnly && smartConnectResult && <SmartConnectBanner {...smartConnectResult} language={language}
          onClose={() => setSmartConnectResult(undefined)} onMapWidth={(mismatch, x, y) => openMapping(mismatch, { x, y })} />}
        {!readOnly && prompt && <WidthMappingPopover key={JSON.stringify([prompt.source, prompt.target, prompt.replaceExisting])}
          prompt={prompt} language={language}
          onClose={() => setPrompt(undefined)} onApply={applyMapping} />}
        {!readOnly && tiePrompt && <TieOffPopover key={tiePrompt.endpoint} prompt={tiePrompt} language={language}
          onClose={() => setTiePrompt(undefined)} onApply={(message) => { setTiePrompt(undefined); bridge.post(message); }} />}
      </main>
      {bridge.preview && state && <CodePreview host={bridge.preview} state={state} language={language}
        cursor={cursor} onCursor={(fileKind, line) => setCursor({ fileKind, line })} />}
    </div>
  );
}
