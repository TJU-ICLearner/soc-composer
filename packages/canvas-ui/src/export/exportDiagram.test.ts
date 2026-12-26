import { afterEach, expect, it, vi } from 'vitest';
import { buildStandaloneSvg, svgToPngDataUrl } from './exportDiagram';

const namespace = 'http://www.w3.org/2000/svg';
const parse = (source: string) => new DOMParser().parseFromString(source, 'image/svg+xml');

afterEach(() => {
  document.body.replaceChildren();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function place(element: Element, x: number, y: number, width: number, height: number) {
  vi.spyOn(element, 'getBoundingClientRect').mockReturnValue(new DOMRect(x, y, width, height));
}

function canvasFixture() {
  const root = document.createElement('main');
  root.innerHTML = `
    <div class="react-flow__viewport">
      <svg width="800" height="400">
        <g class="react-flow__edge">
          <path class="react-flow__edge-path signal-inout" d="M20 40 H160 V120 H280"
            style="stroke: rgb(1, 2, 3); stroke-width: 3px; stroke-dasharray: 3 6; opacity: 0.14" />
          <path class="react-flow__edge-interaction" d="M20 40 H160 V120 H280" />
        </g>
      </svg>
      <div class="react-flow__node">
        <article class="ip-card">
          <div class="ip-header"><span class="ip-heading-text"><strong>u_dma</strong><span>dma_top</span></span></div>
          <div class="pin-row"><strong class="pin-name">gpio</strong><span class="react-flow__handle"></span></div>
        </article>
      </div>
      <article class="boundary-rail"><div class="boundary-title">TOP OUTPUTS</div></article>
      <button class="edge-badge signal-inout">GPIO · 2</button>
    </div>
    <div class="canvas-controls">Smart Connect</div>
    <section class="signal-legend"><h2>信号图例</h2><ul hidden>
      <li class="signal-legend-row signal-inout">
        <span class="signal-legend-label">双向</span><span class="signal-legend-count">7</span>
      </li>
    </ul></section>`;
  document.body.appendChild(root);
  const find = (selector: string) => root.querySelector(selector)!;
  const viewport = find('.react-flow__viewport');
  Object.defineProperty(viewport, 'offsetWidth', { value: 400 });
  place(viewport, 100, 200, 800, 400);
  place(find('.ip-card'), 60, 220, 160, 180);
  place(find('.ip-header'), 60, 220, 160, 80);
  place(find('.ip-heading-text strong'), 74, 232, 90, 30);
  place(find('.ip-heading-text span'), 74, 268, 90, 24);
  place(find('.pin-row'), 60, 300, 160, 40);
  place(find('.pin-name'), 76, 308, 60, 24);
  place(find('.react-flow__handle'), 212, 312, 16, 16);
  place(find('.boundary-rail'), 620, 360, 160, 80);
  place(find('.boundary-title'), 640, 370, 124, 24);
  place(find('.edge-badge'), 290, 272, 90, 30);
  const path = find('.react-flow__edge-path');
  place(path, 140, 280, 520, 160);
  Object.defineProperty(path, 'getScreenCTM', {
    value: () => ({ a: 2, b: 0, c: 0, d: 2, e: 100, f: 200 }),
  });
  return root;
}

it('exports a full drawing as vector SVG with inline paint, normalized coordinates and local markers', () => {
  const root = canvasFixture();
  const serialized = buildStandaloneSvg(root, { theme: 'light', title: 'DMA <GPIO> & 中' });
  const svg = parse(serialized).documentElement;
  expect(svg.localName).toBe('svg');
  expect(svg.namespaceURI).toBe(namespace);
  expect(svg.getAttribute('viewBox')).toMatch(/^0 0 408 \d+$/);
  expect(svg.querySelector('title')?.textContent).toBe('DMA <GPIO> & 中');
  expect(svg.querySelector('svg > rect')?.getAttribute('fill')).toBe('#f8fafc');
  expect(svg.querySelector('[data-kind="node"] rect')?.getAttribute('width')).toBe('80');
  expect(svg.querySelector('[data-kind="boundary-rail"] rect')?.getAttribute('x')).toBe('260');
  expect(svg.querySelector('circle')?.getAttribute('r')).toBe('4');
  for (const value of ['u_dma', 'dma_top', 'gpio', 'TOP OUTPUTS', 'GPIO · 2', '信号图例', '双向 · 7']) {
    expect([...svg.querySelectorAll('text')].map((el) => el.textContent)).toContain(value);
  }
  const wire = svg.querySelector('path[d="M20 40 H160 V120 H280"]')!;
  expect(svg.querySelectorAll('path[d="M20 40 H160 V120 H280"]')).toHaveLength(1);
  expect(wire.getAttribute('transform')).toBe('matrix(1 0 0 1 0 0)');
  expect(wire.getAttribute('stroke')).toBe('rgb(1, 2, 3)');
  expect(wire.getAttribute('stroke-width')).toBe('3');
  expect(wire.getAttribute('stroke-dasharray')).toBe('none');
  for (const attr of ['marker-start', 'marker-end']) {
    const id = wire.getAttribute(attr)?.match(/^url\(#(.+)\)$/)?.[1];
    expect(svg.querySelector(`marker[id="${id}"]`)).toBeTruthy();
  }
  expect(svg.querySelector('foreignObject, style, script, button, link')).toBeNull();
  expect(serialized).not.toContain('var(');
  expect(serialized).not.toContain('Smart Connect');
  expect(root.querySelector('.react-flow__edge-interaction')).toBeTruthy();
});

it('uses the requested theme and produces a valid empty schematic when nothing is drawn', () => {
  const root = document.createElement('div');
  const svg = parse(buildStandaloneSvg(root, { theme: 'dark' })).documentElement;
  expect(svg.querySelector('rect')?.getAttribute('fill')).toBe('#0d1117');
  expect(Number(svg.getAttribute('width'))).toBeGreaterThan(0);
  expect(Number(svg.getAttribute('height'))).toBeGreaterThan(0);
  expect(svg.querySelector('title')?.textContent).toBe('SoC Schematic');
  expect(svg.textContent).toContain('Signal Legend');
});

it('uses the export palette for the entire drawing when it differs from the live canvas theme', () => {
  const root = canvasFixture();
  root.dataset.theme = 'light';
  const svg = parse(buildStandaloneSvg(root, { theme: 'dark' })).documentElement;
  expect(svg.querySelector('[data-kind="node"] rect')?.getAttribute('fill')).toBe('#161b22');
  expect(svg.querySelector('path[transform]')?.getAttribute('stroke')).toBe('#ec4899');
});

function stubRasterization() {
  const drawImage = vi.fn();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D);
  const encode = vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/png;base64,ZmFrZQ==');
  vi.stubGlobal('Image', class {
    onload?: () => void;
    set src(source: string) {
      expect(source).toMatch(/^data:image\/svg\+xml/);
      queueMicrotask(() => this.onload?.());
    }
  });
  return { drawImage, encode };
}

it('renders at default 2× and at a custom scale using standalone or viewBox dimensions', async () => {
  const { drawImage, encode } = stubRasterization();
  await expect(svgToPngDataUrl(`<svg xmlns="${namespace}" width="90" height="32"/>`))
    .resolves.toBe('data:image/png;base64,ZmFrZQ==');
  expect(drawImage).toHaveBeenLastCalledWith(expect.anything(), 0, 0, 180, 64);
  expect(encode).toHaveBeenLastCalledWith('image/png');
  await svgToPngDataUrl(`<svg xmlns="${namespace}" width="100%" viewBox="-10,5,81,31"/>`, 1.25);
  expect(drawImage).toHaveBeenLastCalledWith(expect.anything(), 0, 0, 102, 39);
});

it('rejects malformed input, invalid scales and unavailable canvas or image decoding', async () => {
  const source = `<svg xmlns="${namespace}" width="40" height="20"/>`;
  const context = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  await expect(svgToPngDataUrl('not SVG')).rejects.toThrow('valid SVG');
  await expect(svgToPngDataUrl(source, 0)).rejects.toThrow('positive number');
  await expect(svgToPngDataUrl(`<svg xmlns="${namespace}"/>`)).rejects.toThrow('positive SVG dimensions');
  expect(context).not.toHaveBeenCalled();
  await expect(svgToPngDataUrl(source)).rejects.toThrow('2D canvas context');
  context.mockReturnValue({} as CanvasRenderingContext2D);
  vi.stubGlobal('Image', class {
    onerror?: () => void;
    set src(_source: string) { queueMicrotask(() => this.onerror?.()); }
  });
  await expect(svgToPngDataUrl(source)).rejects.toThrow('SVG could not be loaded');
});
