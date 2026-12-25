import { useLayoutEffect, type RefObject } from 'react';

export function useCanvasPopover(form: RefObject<HTMLFormElement | null>, screenX: number, screenY: number) {
  useLayoutEffect(() => {
    const element = form.current;
    const container = element?.parentElement;
    if (!element || !container) return;
    const place = () => {
      const bounds = container.getBoundingClientRect();
      const anchorX = bounds.left + screenX;
      const anchorY = bounds.top + screenY;
      const card = Array.from(container.querySelectorAll('.ip-card'), (node) => node.getBoundingClientRect())
        .find((rect) => anchorX >= rect.left - 8 && anchorX <= rect.right + 8 &&
          anchorY >= rect.top && anchorY <= rect.bottom);
      const left = screenX - element.offsetWidth - 14;
      const right = screenX + 14;
      const maxX = container.clientWidth - element.offsetWidth - 8;
      const maxY = container.clientHeight - element.offsetHeight - 8;
      const preferLeft = card && anchorX < (card.left + card.right) / 2;
      const x = (preferLeft && left >= 8) || right > maxX ? left : right;
      element.style.left = `${Math.max(8, Math.min(x, maxX))}px`;
      element.style.top = `${Math.max(8, Math.min(screenY + 10, maxY))}px`;
    };
    place();
    element.focus({ preventScroll: true });
    const observer = new ResizeObserver(place);
    observer.observe(container);
    observer.observe(element);
    return () => observer.disconnect();
  }, [form, screenX, screenY]);
}
