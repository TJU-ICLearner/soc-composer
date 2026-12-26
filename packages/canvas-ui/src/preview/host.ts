import type { BreadcrumbEntry, CanvasEdge, CanvasMessage, CanvasNode, CanvasState, ConnectMessage, HostMessage, Language,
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
  savedPositions?: CanvasState['savedPositions'];
  concats?: Record<string, string[]>;
}

const identifier = /^[a-zA-Z_][\w$]*$/;
const busStem = (name: string) => name.toLowerCase().replace(/^(?:(?:m\d+|s\d*|apb|axi|sram|mem|fifo\d*)_)+/, '').replaceAll('_', '');
const edits = new Set<HostMessage['type']>(['promoteToTop', 'renameTopPort', 'removeTopPort', 'setTieOff', 'setFloating',
  'smartConnect', 'connect', 'disconnect', 'updateInstance', 'duplicateInstance', 'removeInstance', 'renameNet',
  'connectBus', 'toggleInvert', 'setConcat', 'saveLayout', 'clearLayout']);

export function createPreviewHost(send: (message: CanvasMessage) => void): PreviewHost {
  const connections = acceptanceEdges();
  const root: PreviewProject = {
    entry: { instance: 'acceptance_top', module: 'acceptance_top', specPath: 'acceptance_example.yaml' },
    nodes: acceptanceNodes(), connections, baseline: acceptanceSmartConnectEdges(connections),
  };
  const projects = new Map<string, PreviewProject>([['', root]]);
  const histories = new WeakMap<PreviewProject, { undo: PreviewProject[]; redo: PreviewProject[] }>();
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
    }, project.concats);
    snapshot.state.savedPositions = structuredClone(project.savedPositions);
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

  function connect(message: ConnectMessage, mismatches?: SmartConnectMismatch[]) {
    const { nodes, connections } = project;
    if (message.isBus) {
      connectBus(message.source, message.target, message.replaceExisting);
      return;
    }
    const pins = endpoints(nodes);
    const source = pins.get(message.source);
    const target = pins.get(message.target);
    if (!source || !target || source.pin.endpoint === target.pin.endpoint) return;
    const outgoing = source.node.kind === 'top_inputs' || source.pin.direction !== 'INPUT';
    const incoming = target.node.kind === 'top_outputs' || target.pin.direction !== 'OUTPUT';
    if (!outgoing || !incoming || project.concats?.[message.target]) return;
    const existing = connections.find((edge) => edge.targetEndpoint === message.target);
    const id = existing?.sourceEndpoint === message.source ? existing.id : `conn_${sequence}`;
    const edge = fixtureEdge(id, message.source, message.target, message.widthMapping, message, pins);
    if (existing?.sourceEndpoint === message.source) Object.assign(edge, {
      invert: existing.invert, netName: existing.netName, label: existing.label,
    });
    const { sourceWidth, targetWidth, allowedMappings } = edge;
    if (!message.widthMapping && sourceWidth != null && targetWidth != null && allowedMappings?.length) {
      if (mismatches) mismatches.push({ source: message.source, target: message.target, sourceWidth, targetWidth, allowedMappings,
        rule: 'Bus / interface bundle', reason: `Width mismatch: ${sourceWidth} → ${targetWidth}` });
      else send({ type: 'widthMismatch', prompt: {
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
    if (!mismatches) publish();
    return true;
  }

  function connectBus(sourceGroup: string, targetGroup: string, replaceExisting = false) {
    const groups = project.nodes.flatMap((node) => node.busGroups);
    const source = groups.find((group) => group.id === sourceGroup.replace(/::opposite$/, ''));
    const target = groups.find((group) => group.id === targetGroup.replace(/::opposite$/, ''));
    if (!source || !target || source === target) return;
    const pins = endpoints(project.nodes);
    const role = (endpoint: string) => {
      const { node, pin } = pins.get(endpoint)!;
      if (node.kind === 'top_inputs' || (node.kind === 'ip' && pin.direction === 'OUTPUT')) return 'driver';
      if (node.kind === 'top_outputs' || (node.kind === 'ip' && pin.direction === 'INPUT')) return 'sink';
    };
    const widthMismatches: SmartConnectMismatch[] = [];
    let applied = 0;
    for (const pin of source.pins) {
      const match = target.pins.filter((candidate) => busStem(candidate.portName) === busStem(pin.portName));
      if (match.length !== 1) continue;
      const from = pin.endpoint;
      const to = match[0].endpoint;
      const pair = role(from) === 'driver' && role(to) === 'sink' ? [from, to] :
        role(to) === 'driver' && role(from) === 'sink' ? [to, from] : undefined;
      if (pair && connect({ type: 'connect', source: pair[0], target: pair[1], replaceExisting }, widthMismatches)) applied++;
    }
    publish();
    if (widthMismatches.length) send({ type: 'smartConnectResult', applied, skipped: widthMismatches.length, widthMismatches });
  }

  function smartConnect() {
    const { nodes, connections, baseline } = project;
    const pins = endpoints(nodes);
    const driven = new Set(connections.map((edge) => edge.targetEndpoint));
    const widthMismatches: SmartConnectMismatch[] = [];
    let applied = 0;
    for (const edge of baseline) {
      const { sourceEndpoint: source, targetEndpoint: target, sourceWidth, targetWidth, allowedMappings } = edge;
      if (driven.has(target) || project.concats?.[target] || pins.get(source)?.pin.isFloating || pins.get(target)?.pin.tieOff) continue;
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
    if (!source || source.node.kind !== 'ip' || connections.some((edge) => touches(edge, endpoint)) ||
      Object.entries(project.concats ?? {}).some(([target, sources]) => target === endpoint || sources.includes(endpoint))) return;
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
    remapEndpoints((endpoint) => endpoint === oldEndpoint ? newEndpoint : endpoint);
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
    removeConcats((ref) => ref === endpoint);
    publish();
  }

  function remapEndpoints(remap: (endpoint: string) => string) {
    const pins = endpoints(project.nodes);
    const remapEdge = (edge: CanvasEdge) => {
      const source = remap(edge.sourceEndpoint);
      const target = remap(edge.targetEndpoint);
      if (source === edge.sourceEndpoint && target === edge.targetEndpoint) return edge;
      const next = fixtureEdge(edge.id, source, target, edge.widthMapping, {
        msb: edge.mappingMsb, lsb: edge.mappingLsb, customPad: edge.mappingCustom,
      }, pins);
      const oldPortName = edge.sourceEndpoint.startsWith('TOP:') ? edge.sourceEndpoint.slice(4) : edge.sourceEndpoint.split('.').at(-1);
      return { ...next, invert: edge.invert,
        ...(edge.netName !== oldPortName ? { netName: edge.netName, label: edge.label } : {}) };
    };
    project.connections = project.connections.map(remapEdge);
    project.baseline = project.baseline.map(remapEdge);
    if (project.concats) project.concats = Object.fromEntries(Object.entries(project.concats)
      .map(([target, sources]) => [remap(target), sources.map(remap)]));
  }

  function removeConcats(matches: (endpoint: string) => boolean) {
    if (project.concats) project.concats = Object.fromEntries(Object.entries(project.concats)
      .filter(([target, sources]) => !matches(target) && !sources.some(matches)));
  }

  function editInstance(message: Extract<HostMessage, { type: 'updateInstance' | 'duplicateInstance' | 'removeInstance' }>) {
    const name = message.instanceName;
    const node = project.nodes.find((node) => node.id === name && node.kind === 'ip');
    if (!node) return;
    const belongs = (endpoint: string) => endpoint.startsWith(`${name}.`);
    if (message.type === 'removeInstance') {
      project.nodes = project.nodes.filter((node) => node.id !== name);
      project.connections = project.connections.filter((edge) => !belongs(edge.sourceEndpoint) && !belongs(edge.targetEndpoint));
      project.baseline = project.baseline.filter((edge) => !belongs(edge.sourceEndpoint) && !belongs(edge.targetEndpoint));
      removeConcats(belongs);
      if (project.savedPositions) delete project.savedPositions[name];
    } else {
      const taken = (id: string) => project.nodes.some((node) => node.id === id);
      let next = message.newName ?? name;
      if (message.type === 'duplicateInstance' && !message.newName) {
        let index = 1;
        while (taken(`${name}_${index}`)) index++;
        next = `${name}_${index}`;
      }
      if (!identifier.test(next) || (next !== name && taken(next)) ||
        (message.type === 'duplicateInstance' && next === name)) return;
      const retitle = (instance: CanvasNode) => {
        instance.id = instance.title = next;
        for (const group of instance.busGroups) {
          group.id = next + group.id.slice(name.length);
          for (const pin of group.pins) pin.endpoint = next + pin.endpoint.slice(name.length);
        }
      };
      if (message.type === 'duplicateInstance') {
        const duplicate = structuredClone(node);
        retitle(duplicate);
        for (const { pins } of duplicate.busGroups) {
          for (const pin of pins) { pin.tieOff = ''; pin.isFloating = false; }
        }
        project.nodes = [...project.nodes, duplicate];
      } else {
        if (message.params) node.params = { ...message.params };
        if (next !== name) {
          retitle(node);
          remapEndpoints((endpoint) => belongs(endpoint) ? next + endpoint.slice(name.length) : endpoint);
          const position = project.savedPositions && Object.hasOwn(project.savedPositions, name) ? project.savedPositions[name] : undefined;
          if (position && project.savedPositions) {
            delete project.savedPositions[name];
            project.savedPositions = { ...project.savedPositions, [next]: position };
          }
        }
      }
    }
    publish();
  }

  function setConcat(target: string, sources: string[]) {
    const pins = endpoints(project.nodes);
    const sink = pins.get(target);
    if (!sources.length || !sink || sink.pin.tieOff ||
      !(sink.node.kind === 'top_outputs' || (sink.node.kind === 'ip' && sink.pin.direction === 'INPUT')) ||
      project.connections.some((edge) => edge.targetEndpoint === target)) return;
    const widths = sources.map((endpoint) => {
      const entry = pins.get(endpoint);
      if (entry?.node.kind === 'top_inputs' || (entry?.node.kind === 'ip' && entry.pin.direction === 'OUTPUT')) return entry.pin.width;
      return null;
    });
    if (widths.some((width) => !width) || widths.reduce<number>((sum, width) => sum + (width ?? 0), 0) !== sink.pin.width) return;
    project.concats = { ...project.concats, [target]: [...sources] };
    for (const endpoint of sources) pins.get(endpoint)!.pin.isFloating = false;
    publish();
  }

  return {
    receive(message) {
      const editable = Boolean(project.entry.specPath);
      const before = editable && edits.has(message.type) ? structuredClone(project) : undefined;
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
          if (item?.node.kind !== 'ip' || project.connections.some((edge) => touches(edge, message.endpoint)) ||
            Object.entries(project.concats ?? {}).some(([target, sources]) =>
              target === message.endpoint || sources.includes(message.endpoint))) break;
          if (message.type === 'setTieOff' && item.pin.direction === 'INPUT') item.pin.tieOff = message.value;
          else if (message.type === 'setFloating' && item.pin.direction === 'OUTPUT') item.pin.isFloating = message.floating;
          else break;
          publish();
          break;
        }
        case 'smartConnect': if (editable) smartConnect(); break;
        case 'connect': if (editable) connect(message); break;
        case 'connectBus': if (editable) connectBus(message.sourceGroup, message.targetGroup, message.replaceExisting); break;
        case 'updateInstance':
        case 'duplicateInstance':
        case 'removeInstance': if (editable) editInstance(message); break;
        case 'renameNet':
          if (editable && identifier.test(message.newName)) {
            project.connections = project.connections.map((edge) => edge.netId === message.netId
              ? { ...edge, netName: message.newName, label: message.newName } : edge);
            publish();
          }
          break;
        case 'toggleInvert':
          if (editable) {
            project.connections = project.connections.map((edge) => !edge.isInout && edge.connIds.includes(message.connId)
              ? { ...edge, invert: message.invert } : edge);
            publish();
          }
          break;
        case 'setConcat': if (editable) setConcat(message.target, message.sources); break;
        case 'saveLayout':
          if (editable) { project.savedPositions = { ...project.savedPositions, ...message.positions }; publish(); }
          break;
        case 'clearLayout':
          if (editable) { project.savedPositions = undefined; publish(); }
          break;
        case 'undo':
        case 'redo': {
          const history = editable ? histories.get(project) : undefined;
          const snapshot = history?.[message.type].pop();
          if (history && snapshot) {
            history[message.type === 'undo' ? 'redo' : 'undo'].push(structuredClone(project));
            // Assign optional fields as well when an older snapshot predates their creation.
            Object.assign(project, { savedPositions: undefined, concats: undefined }, snapshot);
            publish();
          }
          break;
        }
        case 'disconnect':
          if (!editable) break;
          project.connections = project.connections.filter((edge) => !message.connIds?.includes(edge.id) &&
            (!message.endpoint || !touches(edge, message.endpoint)));
          if (message.endpoint) removeConcats((ref) => ref === message.endpoint);
          publish();
          break;
        case 'runVerilator':
          window.setTimeout(() => send({
            type: 'verilatorResult', passed: true, walltimeMs: 8, message: 'Simulated Verilator result for the standalone preview.',
          }), 160);
          break;
        case 'applyQuickFix':
        case 'exportDiagram': break;
      }
      if (before && JSON.stringify(before) !== JSON.stringify(project)) {
        const history = histories.get(project) ?? { undo: [], redo: [] };
        history.undo.push(before);
        history.redo = [];
        histories.set(project, history);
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
