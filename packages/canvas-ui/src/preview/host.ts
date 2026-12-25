import type { BreadcrumbEntry, CanvasEdge, CanvasMessage, CanvasNode, ConnectMessage, HostMessage, Language,
  SmartConnectMismatch, Theme } from '../types';
import { acceptanceEdges, acceptanceNodes, acceptanceSmartConnectEdges, acceptanceState, emptyRail, endpoints,
  fixtureEdge, previewSubCanvas } from './fixture';

export type RevealMessage = Extract<HostMessage, { type: 'revealSource' }>;

export interface PreviewHost {
  receive(message: HostMessage): void;
  readYaml(): string;
  readRtl(path: string): string;
  subscribeReveal(listener: (message: RevealMessage) => void): () => void;
}

interface PreviewProject {
  entry: BreadcrumbEntry;
  nodes: CanvasNode[];
  connections: CanvasEdge[];
  baseline: CanvasEdge[];
}

export function createPreviewHost(send: (message: CanvasMessage) => void): PreviewHost {
  const connections = acceptanceEdges();
  const root: PreviewProject = {
    entry: { instance: 'acceptance_top', module: 'acceptance_top', specPath: 'acceptance_example.yaml' },
    nodes: acceptanceNodes(), connections, baseline: acceptanceSmartConnectEdges(connections),
  };
  const projects = new Map<string, PreviewProject>([['', root]]);
  let trail = [root];
  let project = root;
  let folded = true;
  let language: Language = 'en';
  let theme: Theme = 'light';
  let sequence = 50;
  let yaml = '';
  const revealListeners = new Set<(message: RevealMessage) => void>();

  function publish() {
    const { nodes, connections, entry } = project;
    const snapshot = acceptanceState(connections, folded, nodes, {
      mode: entry.specPath ? 'editable' : 'readonly_rtl', canPromoteEditable: !entry.specPath,
      rtlFile: entry.sourceFile, specPath: entry.specPath, breadcrumb: trail.map((item) => ({ ...item.entry })),
    });
    yaml = snapshot.yaml;
    send({ type: 'state', state: snapshot.state, language, bundleBuses: folded, theme });
  }

  function reveal(message: RevealMessage) {
    revealListeners.forEach((listener) => listener(message));
    if (message.file !== 'rtl') send({ type: 'cursorChanged', fileKind: message.file, line: message.line });
  }

  function drillDown(instance: string, module: string) {
    const node = project.nodes.find((item) => item.id === instance && item.subtitle === module && item.hasChildren);
    if (!node) return;
    const key = [...trail.slice(1).map((item) => item.entry.instance), instance].join('/');
    let child = projects.get(key);
    if (!child) {
      const { nodes, edges } = previewSubCanvas(module);
      child = { entry: { instance, module, sourceFile: node.sourceFile }, nodes, connections: [...edges], baseline: edges };
      projects.set(key, child);
    }
    trail = [...trail, child];
    project = child;
    publish();
  }

  function connect(message: ConnectMessage) {
    const { nodes, connections } = project;
    if (message.isBus) {
      const groups = nodes.flatMap((node) => node.busGroups);
      const source = groups.find((group) => group.id === message.source);
      const target = groups.find((group) => group.id === message.target);
      if (!source || !target) return;
      for (const pin of source.pins) {
        const match = target.pins.find((candidate) => candidate.width === pin.width &&
          (candidate.portName === pin.portName || pin.portName.endsWith(`_${candidate.portName}`) ||
            candidate.portName.endsWith(`_${pin.portName}`)));
        if (match) connect({ type: 'connect', source: pin.endpoint, target: match.endpoint });
      }
      return;
    }
    const pins = endpoints(nodes);
    const source = pins.get(message.source);
    const target = pins.get(message.target);
    if (!source || !target || source.pin.endpoint === target.pin.endpoint) return;
    const outgoing = source.node.kind === 'top_inputs' || source.pin.direction !== 'INPUT';
    const incoming = target.node.kind === 'top_outputs' || target.pin.direction !== 'OUTPUT';
    if (!outgoing || !incoming) return;
    const existing = connections.find((edge) => edge.targetEndpoint === message.target);
    const id = existing?.sourceEndpoint === message.source ? existing.id : `conn_${sequence}`;
    const edge = fixtureEdge(id, message.source, message.target, message.widthMapping, message, pins);
    const { sourceWidth, targetWidth, allowedMappings } = edge;
    if (!message.widthMapping && sourceWidth != null && targetWidth != null && allowedMappings?.length) {
      send({ type: 'widthMismatch', prompt: {
        source: message.source, target: message.target, sourceWidth, targetWidth, allowedMappings, screenX: 0, screenY: 0,
      } });
      return;
    }
    if (!message.replaceExisting && (existing || target.pin.tieOff)) return;
    if (message.widthMapping && message.widthMapping !== 'FULL' && !allowedMappings?.includes(message.widthMapping)) return;
    if (id !== existing?.id) sequence++;
    target.pin.tieOff = '';
    source.pin.isFloating = false;
    project.connections = existing ? connections.map((prior) => prior === existing ? edge : prior) : [...connections, edge];
    publish();
  }

  function smartConnect() {
    const { nodes, connections, baseline } = project;
    const pins = endpoints(nodes);
    const driven = new Set(connections.map((edge) => edge.targetEndpoint));
    const widthMismatches: SmartConnectMismatch[] = [];
    let applied = 0;
    for (const edge of baseline) {
      const { sourceEndpoint: source, targetEndpoint: target, sourceWidth, targetWidth, allowedMappings } = edge;
      if (driven.has(target) || pins.get(source)?.pin.isFloating || pins.get(target)?.pin.tieOff) continue;
      if (sourceWidth !== targetWidth) {
        if (sourceWidth != null && targetWidth != null && allowedMappings?.length) widthMismatches.push({
          source, target, sourceWidth, targetWidth, allowedMappings, rule: 'WIDTH_MISMATCH', reason: 'The endpoints have different widths.',
        });
        continue;
      }
      connections.push({ ...edge });
      driven.add(target);
      applied++;
    }
    publish();
    send({ type: 'smartConnectResult', applied, skipped: widthMismatches.length, widthMismatches });
  }

  function promote(endpoint: string, preferredName?: string) {
    const { nodes, connections } = project;
    const pins = endpoints(nodes);
    const source = pins.get(endpoint);
    if (!source || source.node.kind !== 'ip' || connections.some((edge) => touches(edge, endpoint))) return;
    const { direction, portName } = source.pin;
    const kind = direction === 'INPUT' ? 'top_inputs' : direction === 'OUTPUT' ? 'top_outputs' : 'top_inouts';
    let name = preferredName ?? portName;
    if (!/^[a-zA-Z_][\w$]*$/.test(name) || (preferredName && pins.has(`TOP:${name}`))) return;
    let suffix = 2;
    while (pins.has(`TOP:${name}`)) name = `${portName}_${suffix++}`;
    const topEndpoint = `TOP:${name}`;
    source.pin.tieOff = '';
    source.pin.isFloating = false;
    let rail = nodes.find((node) => node.kind === kind);
    if (!rail) {
      rail = emptyRail(kind);
      nodes.push(rail);
    }
    rail.busGroups.push({ id: topEndpoint, label: name, protocol: '', side: kind === 'top_outputs' ? 'left' : 'right', count: 1,
      pins: [{ ...source.pin, portName: name, endpoint: topEndpoint }] });
    const pair = direction === 'OUTPUT' ? [endpoint, topEndpoint] : [topEndpoint, endpoint];
    connections.push(fixtureEdge(`conn_${sequence++}`, pair[0], pair[1], 'FULL', {}, endpoints(nodes)));
    publish();
  }

  function rename(oldName: string, name: string) {
    const { nodes } = project;
    const pins = endpoints(nodes);
    const oldEndpoint = `TOP:${oldName}`;
    const newEndpoint = `TOP:${name}`;
    const item = pins.get(oldEndpoint);
    if (!item || !/^[a-zA-Z_][\w$]*$/.test(name) || pins.has(newEndpoint)) return;
    item.pin.endpoint = newEndpoint;
    item.pin.portName = name;
    if (item.group.id === oldEndpoint) {
      item.group.id = newEndpoint;
      item.group.label = name;
    }
    const updated = endpoints(nodes);
    const remap = (edge: CanvasEdge) => {
      if (!touches(edge, oldEndpoint)) return edge;
      const source = edge.sourceEndpoint === oldEndpoint ? newEndpoint : edge.sourceEndpoint;
      const target = edge.targetEndpoint === oldEndpoint ? newEndpoint : edge.targetEndpoint;
      return fixtureEdge(edge.id, source, target, edge.widthMapping, {
        msb: edge.mappingMsb, lsb: edge.mappingLsb, customPad: edge.mappingCustom,
      }, updated);
    };
    project.connections = project.connections.map(remap);
    project.baseline = project.baseline.map(remap);
    publish();
  }

  function remove(name: string) {
    const endpoint = `TOP:${name}`;
    const item = endpoints(project.nodes).get(endpoint);
    if (!item) return;
    item.group.pins = item.group.pins.filter((pin) => pin.endpoint !== endpoint);
    item.group.count = item.group.pins.length;
    if (!item.group.count) item.node.busGroups = item.node.busGroups.filter((group) => group !== item.group);
    project.connections = project.connections.filter((edge) => !touches(edge, endpoint));
    project.baseline = project.baseline.filter((edge) => !touches(edge, endpoint));
    publish();
  }

  return {
    receive(message) {
      const editable = Boolean(project.entry.specPath);
      switch (message.type) {
        case 'ready': publish(); break;
        case 'toggleBundle': folded = message.bundleBuses; publish(); break;
        case 'toggleLanguage':
          language = message.language;
          send({ type: 'languageChanged', language });
          break;
        case 'toggleTheme':
          theme = message.theme;
          send({ type: 'themeChanged', theme });
          break;
        case 'openYaml': reveal({ type: 'revealSource', file: 'yaml', line: 1 }); break;
        case 'revealSource': reveal(message); break;
        case 'drillDown': drillDown(message.instance, message.module); break;
        case 'navigateBreadcrumb':
          if (Number.isInteger(message.depth) && message.depth >= 0 && message.depth < trail.length - 1) {
            trail = trail.slice(0, message.depth + 1);
            project = trail[message.depth];
            publish();
          }
          break;
        case 'promoteSubProject':
          if (!editable) {
            project.entry.specPath = `subprojects/${project.entry.instance}.yaml`;
            publish();
          }
          break;
        case 'promoteToTop': if (editable) promote(message.endpoint, message.portName); break;
        case 'renameTopPort': if (editable) rename(message.oldName, message.newName); break;
        case 'removeTopPort': if (editable) remove(message.portName); break;
        case 'setTieOff':
        case 'setFloating': {
          if (!editable) break;
          const item = endpoints(project.nodes).get(message.endpoint);
          if (item?.node.kind !== 'ip' || project.connections.some((edge) => touches(edge, message.endpoint))) break;
          if (message.type === 'setTieOff' && item.pin.direction === 'INPUT') item.pin.tieOff = message.value;
          else if (message.type === 'setFloating' && item.pin.direction === 'OUTPUT') item.pin.isFloating = message.floating;
          else break;
          publish();
          break;
        }
        case 'smartConnect': if (editable) smartConnect(); break;
        case 'connect': if (editable) connect(message); break;
        case 'disconnect':
          if (!editable) break;
          project.connections = project.connections.filter((edge) => !message.connIds?.includes(edge.id) &&
            (!message.endpoint || !touches(edge, message.endpoint)));
          publish();
          break;
        case 'runVerilator':
          window.setTimeout(() => send({
            type: 'verilatorResult', passed: true, walltimeMs: 8, message: 'Simulated Verilator result for the standalone preview.',
          }), 160);
          break;
        case 'applyQuickFix': break;
      }
    },
    readYaml: () => yaml,
    readRtl(path) {
      const node = [...projects.values()].flatMap((item) => item.nodes).find((item) => item.sourceFile === path);
      if (!node) return '';
      const ports = node.busGroups.flatMap((group) => group.pins.map((pin) =>
        `  ${pin.direction.toLowerCase()} wire ${pin.range ? `${pin.range} ` : ''}${pin.portName}`));
      return `module ${node.subtitle} (\n${ports.join(',\n')}\n);\nendmodule`;
    },
    subscribeReveal(listener) {
      revealListeners.add(listener);
      return () => { revealListeners.delete(listener); };
    },
  };
}

function touches(edge: CanvasEdge, endpoint: string) {
  return edge.sourceEndpoint === endpoint || edge.targetEndpoint === endpoint;
}
