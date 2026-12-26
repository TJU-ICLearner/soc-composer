import { useLayoutEffect, type CSSProperties } from 'react';
import { useUpdateNodeInternals, type Node, type NodeProps } from '@xyflow/react';
import { strings } from '../i18n';
import { REGION_SUMMARY_HEIGHT, type RegionSocket } from '../layout/regions';
import type { CanvasRegion, Language } from '../types';
import { NodeSocket } from './NodeSocket';

export type RegionFlowNode = Node<{
  region: CanvasRegion;
  collapsed: boolean;
  sockets: RegionSocket[];
  language: Language;
  onToggle: () => void;
}, 'region'>;

export function RegionNode({ id, data, width, height }: NodeProps<RegionFlowNode>) {
  const { region, collapsed, sockets, language, onToggle } = data;
  const copy = strings(language);
  const updateNodeInternals = useUpdateNodeInternals();
  const socketIds = JSON.stringify(sockets.map(({ id }) => id));
  useLayoutEffect(() => updateNodeInternals(id), [id, collapsed, socketIds, width, height, updateNodeInternals]);
  return <section className="region-node" data-collapsed={collapsed} aria-label={region.label}
    style={{ '--region-accent': region.color } as CSSProperties}>
    <header className="region-header nodrag nopan">
      <strong title={region.label}>{region.label}</strong><span>· {copy.regionSize(region.nodeIds.length)}</span>
      <button type="button" aria-expanded={!collapsed} aria-label={(collapsed ? copy.expand : copy.collapse)(region.label)}
        onClick={onToggle}>{collapsed ? '▸' : '▾'}</button>
    </header>
    {collapsed && (['left', 'right'] as const).flatMap((side) => {
      const ports = sockets.filter((socket) => socket.side === side);
      return ports.map((socket, index) => <NodeSocket key={socket.id} {...socket} readOnly
        style={{ top: 8 + (REGION_SUMMARY_HEIGHT - 16) * (index + 1) / (ports.length + 1) }} />);
    })}
  </section>;
}
