# Clouisle Frontend

Clouisle frontend is a **static single-page application** built with **Vite 7**, **React 19**, **React Router 7**, **TypeScript**, **Tailwind CSS**, and **shadcn/ui**. It no longer requires a Node.js runtime in production: `bun run build` emits `frontend/dist`, which the frontend gateway serves while proxying `/api/*` to FastAPI.

---

## 🛠️ Tech Stack & Architecture

- **Build & dev server**: Vite 7 (`vite`, `vite preview`)
- **Routing**: React Router 7 (`app/routes.tsx`); page modules are lazy-loaded per route
- **Runtime & Package Manager**: Bun
- **UI Components & Styling**: Tailwind CSS, Radix UI primitives, Lucide Icons
- **Flow & Canvas Editor**: React Flow / `@xyflow/react` (Workflow Graph Builder)
- **Internationalization**: `use-intl` (the standalone next-intl core) with the existing en/zh catalogs and lexical-scope linting (`bun run i18n:lint`, `bun run i18n:check`)
- **State & Data Fetching**: Axios with unified response/toast error interceptor, SWR / React Hooks
- **Testing**: Bun test with isolated DOM mocking and strict LCOV code coverage gate

---

## 🚀 Getting Started

### 1. Install Dependencies

```bash
bun install
```

### 2. Configure Environment

The Vite config reads the repository root `.env` (`envDir: ..`) so local
development uses the same `BACKEND_INTERNAL_URL` as Compose and Helm.

```bash
# Backend used by the Vite /api proxy (default http://localhost:8000)
BACKEND_INTERNAL_URL=http://localhost:8000

# Optional: extra dev hostnames (comma-separated)
DEV_ALLOWED_ORIGINS=

# Optional: exposed to the browser as import.meta.env.VITE_*
VITE_APP_VERSION=0.1.0
VITE_BUILD_DATE=2026-02-08

# Optional: override the collaboration WebSocket base URL
# (defaults to the current origin + /api/v1/colsland/collab)
VITE_COLLAB_URL=
```

### 3. Start Development Server

```bash
bun dev
```

The application is served at [http://localhost:3000](http://localhost:3000). The
port is strict because OAuth callbacks expect it. `/api/*` is proxied to
`BACKEND_INTERNAL_URL`; SSE responses stream through unmodified and WebSocket
upgrades are forwarded for document collaboration.

---

## 📦 Directory Structure

```
frontend/
├── index.html            # Static HTML shell (share-metadata markers)
├── main.tsx              # Browser entry: providers + RouterProvider
├── app/                  # Route components and layouts (React Router)
│   ├── routes.tsx        # Route table (lazy page modules)
│   ├── router.tsx        # createBrowserRouter
│   ├── (auth)/           # Authentication: login, register, reset-password, totp-setup, sso-callback
│   ├── (chat)/           # Real-time streaming chat & run execution views
│   ├── (dashboard)/      # Admin dashboard: users, roles, permissions, audit-logs, site-settings, observability
│   ├── (platform)/       # Workspace member views: apps, knowledge bases, capabilities, memories
│   └── (embed)/          # Iframe embed widgets for Agent and Workflow chat
├── components/           # Reusable UI primitives and domain widgets
├── contexts/             # Global React contexts (Auth, Team, Theme)
├── hooks/                # Custom React hooks
├── i18n/                 # Bilingual dictionary catalogs (en, zh)
├── lib/                  # Utilities, API client interceptors, router/i18n adapters
├── public/               # Static assets served as-is (embed.js, fonts, pdfium)
├── scripts/              # i18n, coverage and license automation scripts
└── dist/                 # Production build output (generated)
```

---

## 🧪 Quality & Verification Gates

```bash
# Type check
bun run typecheck

# Lint
bun run lint

# Internationalization validation
bun run i18n:lint
bun run i18n:check

# Run unit tests and verify coverage
bun run test:coverage
bun run coverage:check
```
