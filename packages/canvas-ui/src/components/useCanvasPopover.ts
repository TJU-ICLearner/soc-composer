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
    const floatingControls = '.canvas-controls, .breadcrumb-bar, .sync-pill, .trace-chip, .signal-legend';
    const place = () => {
      const bounds = container.getBoundingClientRect();
      const anchorX = bounds.left + screenX;
      const anchorY = bounds.top + screenY;
      const obstacles = Array.from(container.querySelectorAll(
        `.smart-connect-banner, .ip-card, .port-stub, .boundary-rail, .edge-badge, ${floatingControls}`,
      ), (node) => ({ bounds: node.getBoundingClientRect(), reserved: node.matches(floatingControls),
        stubSide: node.matches('.port-stub') ? node.getAttribute('data-side') : null }));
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
      const reserved = obstacles.filter((obstacle) => obstacle.reserved);
      const columns = [screenX - width / 2, 8, container.clientWidth - width - 8,
        ...reserved.flatMap(({ bounds: box }) => [box.left - bounds.left - width - gap, box.right - bounds.left + gap])];
      const rows = [screenY + gap, 8, container.clientHeight - height - 8,
        ...reserved.flatMap(({ bounds: box }) => [box.top - bounds.top - height - gap, box.bottom - bounds.top + gap])];
      const alternatives = columns.flatMap((x) => rows.map((y) => ({ x, y })))
        .sort((a, b) => Math.hypot(a.x + width / 2 - screenX, a.y - screenY) -
          Math.hypot(b.x + width / 2 - screenX, b.y - screenY));
      candidates.push(...alternatives);
      const positions = candidates.map(({ x, y }) => {
        const left = Math.max(8, Math.min(x, container.clientWidth - width - 8));
        const top = Math.max(8, Math.min(y, container.clientHeight - height - 8));
        const overlap = (items: typeof obstacles) => items.reduce((area, obstacle) =>
          area + overlapArea(bounds.left + left, bounds.top + top, width, height, obstacle.bounds), 0);
        return { left, top, coveredControls: overlap(reserved), overlap: overlap(obstacles) };
      });
      const best = positions.reduce((preferred, position) =>
        position.coveredControls < preferred.coveredControls ||
        (position.coveredControls === preferred.coveredControls && position.overlap < preferred.overlap) ? position : preferred);
      element.style.left = `${best.left}px`;
      element.style.top = `${best.top}px`;
    };
    place();
    element.focus({ preventScroll: true });
    const observer = new ResizeObserver(place);
    observer.observe(container);
    observer.observe(element);
    container.querySelectorAll(floatingControls).forEach((control) => observer.observe(control));
    return () => observer.disconnect();
  }, [form, screenX, screenY]);
}
