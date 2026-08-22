# Blue Pencil — frontend

The React 19 + Vite + TypeScript frontend for Blue Pencil (the "Table Read" workspace). See the [root README](../README.md) for what the app is and how to run everything together.

## Develop

```bash
npm install
npm run dev          # dev server on http://localhost:5173 (expects the backend on :8000)
```

## Gates

```bash
npm run lint         # ESLint
npx tsc --noEmit     # type-check
npm run test:run     # vitest
npm run build        # production build
```

The workspace UI lives under `src/workspace/`. The API client is `src/workspace/api.ts`, which mirrors the backend routers.
