/// <reference types="vite/client" />

import { Position, type EdgeProps } from '@xyflow/react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { signalKinds } from '../graph';
import { acceptanceEdges } from '../preview/fixture';
import stylesheet from '../styles.css?raw';
import { BusEdge, SignalMarkers, type BusFlowEdge } from './BusEdge';

vi.mock('@xyflow/react', async (importOriginal) => {
  const xyflow = await importOriginal<typeof import('@xyflow/react')>();
  const { createPortal } = await import('react-dom');
  return { ...xyflow, EdgeLabelRenderer: ({ children }: { children: ReactNode }) => createPortal(children, document.body) };
});

afterEach(cleanup);

it('renders eight distinct solid signal classes, scoped SVG markers and solid status variants', () => {
  const wire = acceptanceEdges()[0];
  const props: EdgeProps<BusFlowEdge> = {
    id: wire.id, source: wire.sourceNode, target: wire.targetNode,
    sourceX: 0, sourceY: 12, targetX: 100, targetY: 12,
    sourcePosition: Position.Right, targetPosition: Position.Left,
  };
  const { container } = render(<>
    <SignalMarkers prefix="test" />
    <svg>{signalKinds.map((signalKind) => <BusEdge key={signalKind} {...props} id={signalKind}
      data={{ wire: { ...wire, signalKind, hasError: signalKind === 'reset', hasWarning: signalKind === 'clock',
        isStale: signalKind === 'signal' },
        protocol: 'CLOCK', active: false, markerPrefix: 'test', activeSignalFilter: 'irq' }} />)}</svg>
  </>);

  const paths = [...container.querySelectorAll('.bus-edge')];
  expect(paths).toHaveLength(8);
  for (const [index, path] of paths.entries()) {
    const kind = signalKinds[index];
    expect(path.classList.contains(`signal-${kind}`)).toBe(true);
    expect(path.classList.contains(kind === 'irq' ? 'filtered-match' : 'dimmed')).toBe(true);
    expect(path.getAttribute('stroke-dasharray')).toBeNull();
    expect((path as SVGPathElement).style.strokeDasharray).toBe('none');
    expect(path.getAttribute('marker-end')).toBe(kind === 'irq' || kind === 'inout' ? `url(#test-${kind})` : null);
    expect(path.getAttribute('marker-start')).toBe(kind === 'inout' ? 'url(#test-inout)' : null);
  }
  expect(container.querySelector('defs #test-irq path')).toBeTruthy();
  expect(container.querySelector('defs #test-inout')?.getAttribute('orient')).toBe('auto-start-reverse');
  expect(container.querySelector('.signal-reset.error')).toBeTruthy();
  expect(container.querySelector('.signal-clock.warning')).toBeTruthy();
  expect(container.querySelector('.signal-signal.warning')).toBeTruthy();
  expect(stylesheet).toMatch(/\.bus-edge,[^}]+stroke-dasharray:\s*none;/);
  expect([...stylesheet.matchAll(/stroke-dasharray:\s*([^;]+);/g)].map((match) => match[1])).toEqual(['none', 'none']);
});

it('shows an indigo SV interface with a solid amber CDC halo and both badges', () => {
  const wire = { ...acceptanceEdges()[0], interfaceType: 'axi_if', isBus: true, hasWarning: true,
    label: 'AXI · 18', cdcCrossing: { sourceDomain: 'clk_a', targetDomain: 'clk_b', suggestion: 'Add an async FIFO' } };
  const { container } = render(<svg><BusEdge id={wire.id} source={wire.sourceNode} target={wire.targetNode}
    sourceX={0} sourceY={12} targetX={100} targetY={12} sourcePosition={Position.Right} targetPosition={Position.Left}
    data={{ wire, protocol: 'AXI', active: false, markerPrefix: 'test', traced: false }} /></svg>);
  const path = container.querySelector<SVGPathElement>('.bus-edge.signal-sv_interface.cdc-crossing.warning.dimmed')!;
  const halo = container.querySelector('.cdc-halo.dimmed');
  expect(path.style.strokeDasharray).toBe('none');
  expect(halo?.getAttribute('stroke-dasharray')).toBe('none');
  expect(halo?.getAttribute('d')).toBe(path.getAttribute('d'));
  expect(screen.getByText('IF · axi_if').classList.contains('interface-badge')).toBe(true);
  expect(screen.getByText('CDC · clk_a → clk_b').getAttribute('title')).toBe('Add an async FIFO');
  expect(screen.queryByText('AXI · 18')).toBeNull();
  expect(stylesheet).toMatch(/--signal-sv-interface:\s*#4F46E5/);
  expect(stylesheet).toMatch(/--signal-sv-interface:\s*#818CF8/);
  expect(stylesheet).toMatch(/\.signal-sv_interface\s*{[^}]+--signal-weight:\s*3\.2px/);
});

it('edits mismatched mapping badges with the click coordinates and preserves static labels for other wires', () => {
  const wire = acceptanceEdges().find((edge) => edge.widthMapping === 'PART_SELECT')!;
  const onEditMapping = vi.fn();
  const data: BusFlowEdge['data'] = { wire, protocol: '', active: false, markerPrefix: 'test', language: 'zh', onEditMapping };
  const props: EdgeProps<BusFlowEdge> = {
    id: wire.id, source: wire.sourceNode, target: wire.targetNode, sourceX: 0, sourceY: 0,
    targetX: 100, targetY: 0, sourcePosition: Position.Right, targetPosition: Position.Left, data,
  };
  const { container, rerender } = render(<svg><BusEdge {...props} /></svg>);
  const badge = screen.getByRole('button', { name: wire.mappingLabel });
  expect(badge.getAttribute('title')).toBe('点击修改位宽映射');
  expect(badge.className).toContain('mapping-editable nodrag nopan');
  fireEvent.click(badge, { clientX: 42, clientY: 18 });
  expect(onEditMapping).toHaveBeenCalledWith(wire, 42, 18);
  expect(container.querySelector('.bus-edge')?.getAttribute('stroke-dasharray')).toBeNull();

  for (const variant of [
    { ...data, readOnly: true },
    { ...data, wire: { ...wire, allowedMappings: undefined } },
    { ...data, wire: { ...wire, targetWidth: wire.sourceWidth } },
    { ...data, wire: { ...wire, isBus: true } },
  ]) {
    rerender(<svg><BusEdge {...props} data={variant} /></svg>);
    expect(screen.queryByRole('button', { name: wire.mappingLabel })).toBeNull();
    expect(screen.getByText(wire.mappingLabel).tagName).toBe('SPAN');
  }
});

it('adds an inversion badge while tracing controls opacity independently of the legend', () => {
  const wire = { ...acceptanceEdges()[0], invert: true, mappingLabel: '~' };
  const props: EdgeProps<BusFlowEdge> = {
    id: wire.id, source: wire.sourceNode, target: wire.targetNode,
    sourceX: 0, sourceY: 0, targetX: 100, targetY: 0,
    sourcePosition: Position.Right, targetPosition: Position.Left,
    data: { wire, protocol: '', active: false, markerPrefix: 'test', traced: false, activeSignalFilter: 'clock', language: 'zh' },
  };
  const { container, rerender } = render(<svg><BusEdge {...props} /></svg>);
  expect(screen.getByRole('img', { name: '反相信号' }).textContent).toBe('~');
  expect(container.ownerDocument.querySelector('.edge-badge')?.textContent).toBe('~');
  const path = () => container.querySelector('.bus-edge');
  expect(path()?.classList.contains('dimmed')).toBe(true);
  expect(screen.getByRole('img', { name: '反相信号' }).closest('.edge-badge.dimmed')).toBeTruthy();
  expect(path()?.getAttribute('stroke-dasharray')).toBeNull();
  rerender(<svg><BusEdge {...props} data={{ ...props.data!, traced: true, activeSignalFilter: 'reset' }} /></svg>);
  expect(path()?.classList.contains('filtered-match')).toBe(true);
  expect(path()?.classList.contains('dimmed')).toBe(false);
});

it('renders concat convergence edges as 100% solid wires with concat-wire class', () => {
  const wire = { ...acceptanceEdges()[0], concatTarget: 'TOP:debug_status' };
  const props: EdgeProps<BusFlowEdge> = {
    id: '::concat:TOP:debug_status/0', source: wire.sourceNode, target: '::concat:TOP:debug_status',
    sourceX: 0, sourceY: 0, targetX: 100, targetY: 0,
    sourcePosition: Position.Right, targetPosition: Position.Left,
    data: { wire, protocol: '', active: false, markerPrefix: 'test' },
  };
  const { container } = render(<svg><BusEdge {...props} /></svg>);
  const edge = container.querySelector('.bus-edge.concat-wire');
  expect(edge).toBeTruthy();
  expect(edge?.getAttribute('stroke-dasharray')).toBeNull();
});
