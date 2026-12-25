import type { CanvasEdge, CanvasMessage, ConnectMessage, HostMessage, Language, Theme } from '../types';
import { acceptanceEdges, acceptanceNodes, acceptanceState, endpoints, fixtureEdge } from './fixture';

export type RevealMessage = Extract<HostMessage, { type: 'revealSource' }>;

export interface PreviewHost {
  receive(message: HostMessage): void;
  readYaml(): string;
  readRtl(path: string): string;
  subscribeReveal(listener: (message: RevealMessage) => void): () => void;
}

export function createPreviewHost(send: (message: CanvasMessage) => void): PreviewHost {
  let connections = acceptanceEdges();
  let folded = true;
  let language: Language = 'en';
  let theme: Theme = 'light';
  let sequence = 50;
  let yaml = '';
  const nodes = acceptanceNodes();
  let baseline = acceptanceEdges();
  const revealListeners = new Set<(message: RevealMessage) => void>();

  function publish() {
    const snapshot = acceptanceState(connections, folded, nodes);
    yaml = snapshot.yaml;
    send({ type: 'state', state: snapshot.state, language, bundleBuses: folded, theme });
  }

  function reveal(message: RevealMessage) {
    revealListeners.forEach((listener) => listener(message));
    if (message.file !== 'rtl') send({ type: 'cursorChanged', fileKind: message.file, line: message.line });
  }

  function connect(message: ConnectMessage) {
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
    const sourceWidth = source.pin.width ?? 1;
    const targetWidth = target.pin.width ?? 1;
    if (!message.widthMapping && sourceWidth !== targetWidth) {
      const allowedMappings = sourceWidth < targetWidth ? ['EXTEND_ZERO', 'EXTEND_CUSTOM', 'EXTEND_SIGN']
        : ['TRUNCATE', 'PART_SELECT', ...(targetWidth === 1 ? ['BIT_SELECT'] : [])];
      send({ type: 'widthMismatch', prompt: {
        source: message.source, target: message.target, sourceWidth, targetWidth, allowedMappings, screenX: 0, screenY: 0,
      } });
      return;
    }
    if (!message.replaceExisting && connections.some((edge) => edge.targetEndpoint === message.target)) return;
    connections = connections.filter((edge) => edge.targetEndpoint !== message.target);
    connections.push(fixtureEdge(`conn_${sequence++}`, message.source, message.target, message.widthMapping, message, pins));
    publish();
  }

  function promote(endpoint: string, preferredName?: string) {
    const pins = endpoints(nodes);
    const source = pins.get(endpoint);
    if (!source || source.node.kind !== 'ip' || connections.some((edge) => touches(edge, endpoint))) return;
    const { direction, portName } = source.pin;
    const kind = direction === 'INPUT' ? 'top_inputs' : direction === 'OUTPUT' ? 'top_outputs' : 'top_inouts';
    const rail = nodes.find((node) => node.kind === kind)!;
    let name = preferredName ?? portName;
    if (!/^[a-zA-Z_][\w$]*$/.test(name) || (preferredName && pins.has(`TOP:${name}`))) return;
    let suffix = 2;
    while (pins.has(`TOP:${name}`)) name = `${portName}_${suffix++}`;
    const topEndpoint = `TOP:${name}`;
    source.pin.tieOff = '';
    rail.busGroups.push({ id: topEndpoint, label: name, protocol: '', side: kind === 'top_outputs' ? 'left' : 'right', count: 1,
      pins: [{ ...source.pin, portName: name, endpoint: topEndpoint }] });
    const pair = direction === 'OUTPUT' ? [endpoint, topEndpoint] : [topEndpoint, endpoint];
    connections.push(fixtureEdge(`conn_${sequence++}`, pair[0], pair[1], 'FULL', {}, endpoints(nodes)));
    publish();
  }

  function rename(oldName: string, name: string) {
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
      return { ...fixtureEdge(edge.id, source, target, edge.widthMapping, {}, updated), mappingLabel: edge.mappingLabel };
    };
    connections = connections.map(remap);
    baseline = baseline.map(remap);
    publish();
  }

  function remove(name: string) {
    const endpoint = `TOP:${name}`;
    const item = endpoints(nodes).get(endpoint);
    if (!item) return;
    item.group.pins = item.group.pins.filter((pin) => pin.endpoint !== endpoint);
    item.group.count = item.group.pins.length;
    if (!item.group.count) item.node.busGroups = item.node.busGroups.filter((group) => group !== item.group);
    connections = connections.filter((edge) => !touches(edge, endpoint));
    baseline = baseline.filter((edge) => !touches(edge, endpoint));
    publish();
  }

  return {
    receive(message) {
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
        case 'promoteToTop': promote(message.endpoint, message.portName); break;
        case 'renameTopPort': rename(message.oldName, message.newName); break;
        case 'removeTopPort': remove(message.portName); break;
        case 'smartConnect':
          for (const edge of baseline) {
            if (edge.widthMapping === 'FULL' && !connections.some((item) => item.targetEndpoint === edge.targetEndpoint)) {
              connections.push({ ...edge });
            }
          }
          publish();
          break;
        case 'connect': connect(message); break;
        case 'disconnect':
          connections = connections.filter((edge) => !message.connIds?.includes(edge.id) &&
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
      const node = nodes.find((item) => item.sourceFile === path);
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
