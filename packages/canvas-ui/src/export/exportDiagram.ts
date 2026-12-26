import { signalKinds } from '../graph';
import { strings } from '../i18n';
import type { SignalKind, Theme } from '../types';

const svgNamespace = 'http://www.w3.org/2000/svg';
const sans = 'Arial, sans-serif';
const mono = 'Consolas, monospace';
const padding = 24;
const nodeSelector = '.ip-card, .boundary-rail, .region-node[data-collapsed="true"]';
const edgeSelector = 'path.react-flow__edge-path, path.bus-edge';

const palettes = {
  light: {
    background: '#f8fafc', surface: '#ffffff', heading: '#f1f5f9', border: '#cbd5e1', text: '#0f172a', muted: '#475569',
    signals: ['#0284c7', '#e11d48', '#059669', '#7c3aed', '#d97706', '#db2777', '#4f46e5', '#475569'],
  },
  dark: {
    background: '#0d1117', surface: '#161b22', heading: '#1c2435', border: '#2a3342', text: '#dbe5f2', muted: '#93a3b9',
    signals: ['#0ea5e9', '#f43f5e', '#10b981', '#8b5cf6', '#f59e0b', '#ec4899', '#818cf8', '#64748b'],
  },
};

interface Box { x: number; y: number; width: number; height: number }
type Attributes = Record<string, string | number>;

function visible({ width, height }: Box) {
  return width > 0 && height > 0;
}

function ink(value: string, fallback: string) {
  const color = value.trim();
  return /^(?:#[\da-f]{3,8}|rgba?\([^()]+\))$/i.test(color) && color !== 'rgba(0, 0, 0, 0)' ? color : fallback;
}

function kindOf(element: Element): SignalKind {
  return signalKinds.find((kind) => element.classList.contains(`signal-${kind}`)) ?? 'signal';
}

function textOf(element: Element | null) {
  return element?.textContent?.trim() ?? '';
}

export function buildStandaloneSvg(canvasRoot: HTMLElement, options: { theme: Theme; title?: string }): string {
  const owner = canvasRoot.ownerDocument;
  const view = owner.defaultView;
  const computed = (element: Element) => view?.getComputedStyle(element) ?? getComputedStyle(element);
  const palette = palettes[options.theme];
  const signalColor = (kind: SignalKind) => palette.signals[signalKinds.indexOf(kind)];
  const canvasTheme = canvasRoot.closest('[data-theme]')?.getAttribute('data-theme');
  const paint = (value: string, fallback: string) => !canvasTheme || canvasTheme === options.theme
    ? ink(value, fallback)
    : fallback;
  const viewport = canvasRoot.matches('.react-flow__viewport') ? canvasRoot
    : canvasRoot.querySelector<HTMLElement>('.react-flow__viewport') ?? canvasRoot;
  const origin = viewport.getBoundingClientRect();
  const zoom = viewport.offsetWidth && origin.width ? origin.width / viewport.offsetWidth : 1;
  const boxOf = (element: Element): Box => {
    const { left, top, width, height } = element.getBoundingClientRect();
    return { x: (left - origin.left) / zoom, y: (top - origin.top) / zoom, width: width / zoom, height: height / zoom };
  };
  const hasBox = (element: Element) => visible(boxOf(element)) && computed(element).visibility !== 'hidden';
  const document = owner.implementation.createDocument(svgNamespace, 'svg');
  const svg = document.documentElement;
  const defs = add(svg, 'defs');
  const regions = document.createElementNS(svgNamespace, 'g');
  const wires = document.createElementNS(svgNamespace, 'g');
  const cards = document.createElementNS(svgNamespace, 'g');
  const badges = document.createElementNS(svgNamespace, 'g');
  const markers = new Map<string, string>();
  const counts = new Map<SignalKind, number>();
  const wireColors = new Map<SignalKind, string>();
  let bounds: Box | undefined;

  function add(parent: Element, tag: string, attrs: Attributes = {}, value?: string) {
    const shape = document.createElementNS(svgNamespace, tag);
    for (const [key, attr] of Object.entries(attrs)) shape.setAttribute(key, String(attr));
    if (value !== undefined) shape.textContent = value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '');
    parent.appendChild(shape);
    return shape;
  }

  function include(box: Box) {
    if (!bounds) {
      bounds = box;
      return;
    }
    const x = Math.min(box.x, bounds.x);
    const y = Math.min(box.y, bounds.y);
    bounds = {
      x, y,
      width: Math.max(box.x + box.width, bounds.x + bounds.width) - x,
      height: Math.max(box.y + box.height, bounds.y + bounds.height) - y,
    };
  }

  function line(parent: Element, x: number, y: number, endX: number, endY: number, color: string) {
    add(parent, 'line', { x1: x, y1: y, x2: endX, y2: endY, stroke: color });
  }

  function label(parent: Element, value: string, box: Box, attrs: Attributes = {}) {
    if (!value) return;
    add(parent, 'text', { x: box.x, y: box.y + box.height / 2, dy: '0.35em',
      fill: palette.text, 'font-family': sans, 'font-size': 12, ...attrs }, value);
  }

  function domLabel(parent: Element, element: Element, useMono = true, weight = 400) {
    const box = boxOf(element);
    if (!visible(box)) return;
    const style = computed(element);
    label(parent, textOf(element), box, {
      fill: paint(style.color, palette.text), 'font-family': useMono ? mono : sans,
      'font-size': parseFloat(style.fontSize) || 11, 'font-weight': weight,
    });
  }

  function markerFor(color: string, start = false) {
    const key = `${color}:${start}`;
    const existing = markers.get(key);
    if (existing) return existing;
    const id = `wire-arrow-${markers.size}`;
    markers.set(key, id);
    const marker = add(defs, 'marker', {
      id, orient: 'auto', viewBox: '0 0 10 8', refX: start ? 0 : 10, refY: 4,
      markerWidth: 10, markerHeight: 8, markerUnits: 'userSpaceOnUse',
    });
    add(marker, 'path', { d: start ? 'M10 0 L0 4 L10 8 Z' : 'M0 0 L10 4 L0 8 Z', fill: color });
    return id;
  }

  for (const path of canvasRoot.querySelectorAll<SVGPathElement>(edgeSelector)) {
    const d = path.getAttribute('d');
    const style = computed(path);
    if (!d || style.visibility === 'hidden' || style.display === 'none') continue;
    const kind = kindOf(path);
    const color = paint(style.stroke, signalColor(kind));
    wireColors.set(kind, color);
    counts.set(kind, (counts.get(kind) ?? 0) + 1);

    const matrix = path.getScreenCTM?.();
    const transform: Attributes = matrix ? {
      transform: `matrix(${matrix.a / zoom} ${matrix.b / zoom} ${matrix.c / zoom} ${matrix.d / zoom} ${(matrix.e - origin.left) / zoom} ${(matrix.f - origin.top) / zoom})`,
    } : {};
    // Screen bounds also include bends that extend past all of the node boxes.
    include(boxOf(path));
    const strokeWidth = parseFloat(style.strokeWidth) || (kind === 'sv_interface' ? 3.2 :
      kind === 'bus_ctrl' || kind === 'bus_data' ? 2.8 : 1.8);
    if (path.classList.contains('cdc-crossing')) {
      add(wires, 'path', { d, ...transform, fill: 'none', stroke: signalColor('irq'), 'stroke-width': strokeWidth + 4,
        'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'stroke-opacity': 0.54 });
    }
    add(wires, 'path', { d, ...transform, fill: 'none', stroke: color,
      'stroke-width': strokeWidth,
      'stroke-linecap': 'round', 'stroke-linejoin': 'round',
      'marker-end': `url(#${markerFor(color)})`,
      ...(kind === 'inout' ? { 'marker-start': `url(#${markerFor(color, true)})` } : {}),
    });
  }

  for (const region of canvasRoot.querySelectorAll('.region-node[data-collapsed="false"]')) {
    if (!hasBox(region)) continue;
    const box = boxOf(region);
    const header = region.querySelector('.region-header')!;
    const accent = paint(computed(region).borderTopColor, signalColor('sv_interface'));
    include(box);
    add(regions, 'rect', { ...box, rx: 14, fill: accent, 'fill-opacity': 0.09, stroke: accent, 'stroke-opacity': 0.55 });
    for (const part of header.querySelectorAll('strong, span')) domLabel(regions, part, false, 600);
  }

  const containers = [...canvasRoot.querySelectorAll(nodeSelector),
    ...[...canvasRoot.querySelectorAll('.react-flow__node')].filter((node) => !node.querySelector(`${nodeSelector}, .region-node, .concat-junction`))];
  for (const card of containers.filter(hasBox)) {
    const box = boxOf(card);
    const rail = card.classList.contains('boundary-rail');
    const style = computed(card);
    const railKind = card.getAttribute('data-kind');
    const railColor = signalColor(railKind === 'top_inputs' ? 'bus_ctrl' : railKind === 'top_outputs' ? 'irq' : 'bus_data');
    const border = rail ? paint(style.getPropertyValue('--rail-color'), railColor) : palette.border;
    const surface = paint(style.backgroundColor, palette.surface);
    include(box);
    const group = add(cards, 'g', { 'data-kind': rail ? 'boundary-rail' : 'node' });
    add(group, 'rect', { ...box, rx: 11, fill: surface, stroke: border });

    const clipId = `card-${cards.childElementCount}`;
    const clip = add(defs, 'clipPath', { id: clipId });
    add(clip, 'rect', { ...box, rx: 11 });
    const content = add(group, 'g', { 'clip-path': `url(#${clipId})` });
    const header = card.querySelector('.ip-header');
    if (header && hasBox(header)) {
      const area = boxOf(header);
      add(content, 'rect', { ...area, fill: paint(computed(header).backgroundColor, palette.heading) });
      line(content, area.x, area.y + area.height, area.x + area.width, area.y + area.height, palette.border);
    }
    const rows = card.querySelectorAll('.group-row, .pin-row, .boundary-row');
    for (const row of rows) {
      if (!hasBox(row)) continue;
      const area = boxOf(row);
      const base = area.y + area.height;
      line(content, area.x + 8, base, area.x + area.width - 8, base, palette.border);
    }
    const textParts = card.querySelectorAll(
      '.ip-heading-text > :not(.ip-header-meta), .ip-header-meta > *, .ip-summary-badges > *, .region-header strong, .region-header span, ' +
      '.group-reveal strong, .group-count, .pin-direction, .pin-name, .pin-range, .boundary-title, .boundary-chip strong, .boundary-detail',
    );
    for (const part of textParts) domLabel(content, part, !part.matches('.ip-heading-text strong'), part.matches('strong') ? 700 : 400);
    if (!textParts.length) label(content, textOf(card), { ...box, x: box.x + 12 }, { 'font-weight': 700 });

    for (const handle of card.querySelectorAll('.react-flow__handle')) {
      if (!hasBox(handle)) continue;
      const area = boxOf(handle);
      const socket = computed(handle);
      include(area);
      add(group, 'circle', { cx: area.x + area.width / 2, cy: area.y + area.height / 2,
        r: Math.min(area.width, area.height) / 2, fill: paint(socket.backgroundColor, surface),
        stroke: paint(socket.borderTopColor, border) });
    }
    for (const stub of card.querySelectorAll('.port-stub')) {
      if (!hasBox(stub)) continue;
      const area = boxOf(stub);
      const left = stub.getAttribute('data-side') === 'left';
      const color = paint(computed(stub).color, palette.muted);
      const center = area.y + area.height / 2;
      include(area);
      line(group, left ? area.x + area.width : box.x + box.width, center, left ? box.x : area.x, center, color);
      add(group, 'rect', { ...area, rx: 4, fill: surface, stroke: color });
      label(group, textOf(stub), { ...area, x: area.x + 5 }, { fill: color, 'font-family': mono, 'font-size': 11 });
    }
  }

  for (const badge of canvasRoot.querySelectorAll('.edge-badge')) {
    if (!hasBox(badge)) continue;
    const area = boxOf(badge);
    const style = computed(badge);
    const color = paint(style.color, signalColor(kindOf(badge)));
    include(area);
    add(badges, 'rect', { ...area, rx: area.height / 2, fill: paint(style.backgroundColor, palette.surface),
      stroke: paint(style.borderTopColor, color) });
    label(badges, textOf(badge), { ...area, x: area.x + area.width / 2 }, { 'text-anchor': 'middle',
      'font-family': mono, 'font-size': parseFloat(style.fontSize) || 10, 'font-weight': 600, fill: color });
  }

  const graph = bounds ?? { x: 0, y: 0, width: 0, height: 0 };
  const title = options.title?.trim();
  const legend = canvasRoot.querySelector('.signal-legend');
  const legendRows = [...(legend?.querySelectorAll('.signal-legend-row') ?? [])];
  const legendItems = signalKinds.flatMap((kind) => {
    const row = legendRows.find((element) => element.classList.contains(`signal-${kind}`));
    const count = textOf(row?.querySelector('.signal-legend-count') ?? null) || counts.get(kind);
    const name = textOf(row?.querySelector('.signal-legend-label') ?? null) || strings('en').signalLabels[kind];
    return count ? [{ kind, label: `${name} · ${count}` }] : [];
  });
  const cellWidth = 156;
  const legendWidth = Math.min(4, legendItems.length) * cellWidth;
  const width = Math.ceil(Math.max(320, graph.width + padding * 2, legendWidth + padding * 2, (title?.length ?? 0) * 20 + padding * 2));
  const columns = Math.max(1, Math.floor((width - padding * 2) / cellWidth));
  const graphTop = padding + (title ? 48 : 0);
  const legendTop = graphTop + Math.max(graph.height, 72) + padding;
  const height = Math.ceil(legendTop + 30 + Math.ceil(legendItems.length / columns) * 22 + padding);

  svg.setAttribute('width', String(width));
  svg.setAttribute('height', String(height));
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  add(svg, 'title', {}, title || 'SoC Schematic');
  add(svg, 'rect', { width, height, fill: palette.background });
  if (title) {
    label(svg, title, { x: padding, y: padding, width: width - padding * 2, height: 22 },
      { 'font-size': 22, 'font-weight': 700 });
    line(svg, padding, graphTop - 16, width - padding, graphTop - 16, palette.border);
  }
  const content = add(svg, 'g', { transform: `translate(${padding - graph.x} ${graphTop - graph.y})` });
  content.append(regions, wires, cards, badges);

  line(svg, padding, legendTop, width - padding, legendTop, palette.border);
  label(svg, textOf(legend?.querySelector('h2') ?? null) || 'Signal Legend',
    { x: padding, y: legendTop + 8, width: 140, height: 16 }, { 'font-weight': 700 });
  legendItems.forEach(({ kind, label: name }, index) => {
    const x = padding + (index % columns) * cellWidth;
    const y = legendTop + 30 + Math.floor(index / columns) * 22;
    const color = wireColors.get(kind) ?? signalColor(kind);
    add(svg, 'path', { d: `M${x} ${y + 8}h23`, fill: 'none', stroke: color, 'stroke-width': 2,
      'marker-end': `url(#${markerFor(color)})`,
      ...(kind === 'inout' ? { 'marker-start': `url(#${markerFor(color, true)})` } : {}),
    });
    label(svg, name, { x: x + 30, y, width: cellWidth - 30, height: 16 }, { 'font-size': 11, fill: palette.muted });
  });

  return new XMLSerializer().serializeToString(svg);
}

export const exportCanvasToSvg = buildStandaloneSvg;

function dimension(svg: Element, attribute: 'width' | 'height', viewBoxIndex: number) {
  const value = svg.getAttribute(attribute)?.trim().replace(/px$/i, '');
  const explicit = Number(value);
  if (explicit > 0) return explicit;
  return Number(svg.getAttribute('viewBox')?.trim().split(/[\s,]+/)[viewBoxIndex]);
}

export async function svgToPngDataUrl(svgString: string, scale = 2): Promise<string> {
  if (!Number.isFinite(scale) || scale <= 0) throw new Error('PNG scale must be a positive number.');
  const { documentElement: svg } = new DOMParser().parseFromString(svgString, 'image/svg+xml');
  if (svg.localName !== 'svg' || svg.namespaceURI !== svgNamespace) throw new Error('PNG export requires valid SVG.');
  const width = dimension(svg, 'width', 2);
  const height = dimension(svg, 'height', 3);
  const outputWidth = Math.ceil(width * scale);
  const outputHeight = Math.ceil(height * scale);
  if (![outputWidth, outputHeight].every((size) => Number.isSafeInteger(size) && size > 0 && size <= 0xffffffff)) {
    throw new Error('PNG export requires positive SVG dimensions within the canvas size range.');
  }

  const canvas = document.createElement('canvas');
  const context = canvas.getContext('2d');
  if (!context) throw new Error('PNG export requires a browser with a 2D canvas context.');
  canvas.width = outputWidth;
  canvas.height = outputHeight;
  const image = await new Promise<HTMLImageElement>((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('The SVG could not be loaded for PNG export.'));
    image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgString)}`;
  });
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const png = canvas.toDataURL('image/png');
  if (!png.startsWith('data:image/png')) throw new Error('The browser could not encode the PNG at this size.');
  return png;
}
