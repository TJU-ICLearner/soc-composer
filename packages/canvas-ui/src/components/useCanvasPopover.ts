import { useLayoutEffect, type RefObject } from 'react';

function overlapArea(left: number, top: number, width: number, height: number, bounds: DOMRect) {
  const overlapWidth = Math.max(0, Math.min(left + width, bounds.right) - Math.max(left, bounds.left));
  const overlapHeight = Math.max(0, Math.min(top + height, bounds.bottom) - Math.max(top, bounds.top));
  return overlapWidth * overlapHeight;
}

export function useCanvasPopover(form: RefObject<HTMLFormElement | null>, screenX: number, screenY: number) {
  useLayoutEffect(() => {
    const element = form.current;
    const container = element?.parentElement;
    if (!element || !container) return;
    const place = () => {
      const bounds = container.getBoundingClientRect();
      const anchorX = bounds.left + screenX;
      const anchorY = bounds.top + screenY;
      const obstacles = Array.from(container.querySelectorAll(
        '.smart-connect-banner, .ip-card, .port-stub, .boundary-rail, .canvas-controls, .breadcrumb-bar, .signal-legend, .edge-badge',
      ), (node) => ({ bounds: node.getBoundingClientRect(), stubSide: node.matches('.port-stub') ? node.getAttribute('data-side') : null }));
      const anchorObstacle = obstacles.find(({ bounds }) => anchorX >= bounds.left && anchorX <= bounds.right &&
        anchorY >= bounds.top && anchorY <= bounds.bottom);
      const anchor = anchorObstacle?.bounds ?? new DOMRect(anchorX, anchorY, 0, 0);
      const stubSide = anchorObstacle?.stubSide;
      const { offsetWidth: width, offsetHeight: height } = element;
      const gap = 14;
      const left = { x: anchor.left - bounds.left - width - gap, y: screenY + 10 };
      const right = { x: anchor.right - bounds.left + gap, y: screenY + 10 };
      const preferLeft = stubSide ? stubSide === 'left' :
        anchorX < (anchor.left + anchor.right) / 2 || right.x + width > container.clientWidth - 8;
      const verticalX = stubSide === 'left' ? anchor.right - bounds.left - width + gap / 2 :
        stubSide === 'right' ? anchor.left - bounds.left - gap / 2 : screenX - width / 2;
      const candidates = [preferLeft ? left : right, preferLeft ? right : left,
        { x: verticalX, y: anchor.bottom - bounds.top + gap },
        { x: verticalX, y: anchor.top - bounds.top - height - gap },
      ];
      const positions = candidates.map(({ x, y }) => {
        const left = Math.max(8, Math.min(x, container.clientWidth - width - 8));
        const top = Math.max(8, Math.min(y, container.clientHeight - height - 8));
        const overlap = obstacles.reduce((area, obstacle) =>
          area + overlapArea(bounds.left + left, bounds.top + top, width, height, obstacle.bounds), 0);
        return { left, top, overlap };
      });
      const best = positions.reduce((preferred, position) => position.overlap < preferred.overlap ? position : preferred);
      element.style.left = `${best.left}px`;
      element.style.top = `${best.top}px`;
    };
    place();
    element.focus({ preventScroll: true });
    const observer = new ResizeObserver(place);
    observer.observe(container);
    observer.observe(element);
    return () => observer.disconnect();
  }, [form, screenX, screenY]);
}
