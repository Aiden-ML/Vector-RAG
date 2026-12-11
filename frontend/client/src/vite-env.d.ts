/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_ENABLE_LOGGER: string;
  readonly VITE_LOGGER_FILTER: string;
  readonly VITE_FLAT_THREAD: string;
  // Add other env variables here
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare module 'katex/dist/katex.min.css';
declare module 'katex/contrib/copy-tex';
declare module 'katex/dist/contrib/copy-tex.js';
