/// <reference types="vite/client" />

import { Position, type EdgeProps } from '@xyflow/react';
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { signalKinds } from '../graph';
import { acceptanceEdges } from '../preview/fixture';
import stylesheet from '../styles.css?raw';
import { BusEdge, SignalMarkers, type BusFlowEdge } from './BusEdge';

afterEach(cleanup);

it('renders seven distinct solid signal classes, scoped SVG markers and solid status variants', () => {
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
  expect(paths).toHaveLength(7);
  for (const [index, path] of paths.entries()) {
    const kind = signalKinds[index];
    expect(path.classList.contains(`signal-${kind}`)).toBe(true);
    expect(path.classList.contains(kind === 'irq' ? 'filtered-match' : 'dimmed')).toBe(true);
    expect(path.getAttribute('stroke-dasharray')).toBeNull();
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
