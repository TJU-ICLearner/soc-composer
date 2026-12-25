import { Handle, Position } from '@xyflow/react';
import type { BusGroup, PinPort } from '../types';

export function NodeSocket({ id, side, label, folded = false, readOnly = false }: {
  id: string;
  side: BusGroup['side'];
  label: string;
  folded?: boolean;
  readOnly?: boolean;
}) {
  return <Handle id={id} type={side === 'left' ? 'target' : 'source'}
    position={side === 'left' ? Position.Left : Position.Right}
    isConnectable={!folded && !readOnly} aria-hidden={folded || undefined} className={folded ? 'folded-socket' : undefined}
    aria-label={label} title={label} />;
}

export function pinRange(pin: PinPort) {
  return pin.range || (pin.width === null ? '[?]' : pin.width > 1 ? `[${pin.width - 1}:0]` : '');
}
