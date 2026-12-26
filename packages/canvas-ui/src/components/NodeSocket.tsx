import { Handle, Position } from '@xyflow/react';
import type { CSSProperties } from 'react';
import type { BusGroup, PinPort } from '../types';

export function NodeSocket({ id, side, label, folded = false, readOnly = false, proxy = false, onTrace, style }: {
  id: string;
  side: BusGroup['side'];
  label: string;
  folded?: boolean;
  readOnly?: boolean;
  proxy?: boolean;
  onTrace?: (endpoint: string) => void;
  style?: CSSProperties;
}) {
  return <Handle id={id} type={side === 'left' ? 'target' : 'source'}
    position={side === 'left' ? Position.Left : Position.Right}
    style={style}
    isConnectable={!folded && !readOnly && !proxy} aria-hidden={folded || proxy || undefined}
    className={proxy ? 'proxy-socket' : folded ? 'folded-socket' : undefined}
    onMouseDownCapture={(event) => { if (event.altKey && onTrace) event.stopPropagation(); }}
    onClickCapture={(event) => {
      if (!event.altKey || !onTrace) return;
      event.stopPropagation();
      onTrace(id);
    }} aria-label={label} title={label} />;
}

export function pinRange(pin: PinPort) {
  return pin.range || (pin.width === null ? '[?]' : pin.width > 1 ? `[${pin.width - 1}:0]` : '');
}
