/**
 * Workspace API client: thin, typed wrappers over the backend, one file per
 * domain and one function per endpoint. JSON in, JSON out; no retry or caching.
 * Callers import from here, never from the files behind it.
 */
export type { Block, BlockType, Origin } from '../blocks';
export { API_BASE, GENERIC_ERROR_MESSAGE, ManuscriptApiError, errText } from './client';
export * from './documents';
export * from './projects';
export * from './jobs';
export * from './reviews';
export * from './canon';
export * from './story';
export * from './table';
export * from './slips';
export * from './studio';
