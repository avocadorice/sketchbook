export {};

declare global {
  interface Window {
    sketchbookFlushDraft?: () => Promise<void>;
    sketchbookNewDrawing?: () => Promise<boolean>;
    EXCALIDRAW_ASSET_PATH: string;
    practicePadFlushDraft?: () => Promise<void>;
    interviewPadCapture?: () => Promise<string>;
    excalidrawBootFailed?: (error: unknown) => void;
    excalidrawBootComplete?: () => void;
  }
}
