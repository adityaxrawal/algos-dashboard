/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Bearer token sent on POST/PUT/DELETE when the backend sets ALGO_API_TOKEN. */
  readonly VITE_ALGO_API_TOKEN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
