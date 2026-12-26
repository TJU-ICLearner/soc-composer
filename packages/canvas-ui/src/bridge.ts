import { createPreviewHost, type PreviewHost } from './preview/host';
import type { CanvasMessage, HostMessage } from './types';

type Receiver = (message: CanvasMessage) => void;
type VSCodeApi = { postMessage(message: HostMessage): void };
type HostWindow = Window & { acquireVsCodeApi?: () => VSCodeApi };

const inboundTypes = new Set<CanvasMessage['type']>(['state', 'cursorChanged', 'widthMismatch', 'smartConnectResult',
  'verilatorResult', 'languageChanged', 'themeChanged', 'requestExportDiagram', 'requestExportReviewPack', 'openSearch',
  'openProgress', 'stitchPlan', 'instancePreview', 'operationResult', 'syncDiffResult']);

export class HostBridge {
  readonly preview?: PreviewHost;
  private readonly api?: VSCodeApi;
  private readonly subscribers = new Set<Receiver>();

  constructor(private readonly hostWindow: HostWindow = window) {
    this.api = hostWindow.acquireVsCodeApi?.();
    if (!this.api) this.preview = createPreviewHost((message) => this.emit(message));
  }

  post(message: HostMessage) {
    if (this.api) this.api.postMessage(message);
    else this.preview?.receive(message);
  }

  subscribe(receiver: Receiver) {
    if (!this.subscribers.size && this.api) this.hostWindow.addEventListener('message', this.onMessage);
    this.subscribers.add(receiver);
    return () => {
      this.subscribers.delete(receiver);
      if (!this.subscribers.size && this.api) this.hostWindow.removeEventListener('message', this.onMessage);
    };
  }

  private readonly onMessage = (event: MessageEvent) => {
    if (event.data && typeof event.data === 'object' && inboundTypes.has(event.data.type)) this.emit(event.data);
  };

  private emit(message: CanvasMessage) {
    this.subscribers.forEach((receiver) => receiver(message));
  }
}
