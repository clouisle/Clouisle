# Static frontend without a Next.js runtime

## Goal and acceptance

Build the existing React UI into static files. Production serves them without Node.js. Keep existing page paths, query parameters, route layouts, redirects, permissions, languages, SSO callbacks and iframe entry points. New resource IDs must work without a rebuild. Preserve chat previews at `/chat/{id}` without widening Agent access.

## 1. Move rendering and routing into the browser

- Replace the frontend build and entry point with Vite; reuse existing pages and components in React Router. Preserve route groups as layouts and keep the existing not-found page.
- Move request-time locale and site settings into the browser using the existing preferences and public settings endpoint. Replace Next-specific navigation, assets and lazy loading with browser equivalents, retaining existing loading and error behavior.
- Verify every existing page maps to the same URL. Check deep links, refresh, direct access to newly created IDs, back/forward, query strings and unknown routes.
- Local checks: production build and React Router matching across all 74 legacy page URLs, including 25 dynamic patterns exercised with IDs unknown at build time. Browser refresh and back/forward behavior remain part of the deployed verification.

## 2. Preserve behavior at the HTTP boundary

- The frontend gateway serves static files, proxies `/api/*` to FastAPI, and applies iframe response headers at `/embed/*`. API failures and missing bundled assets must not return SPA HTML.
- FastAPI serves the existing chat URL for both browsers and crawlers. The old Next.js server fetched metadata anonymously, and the current Agent lookup requires authentication regardless of visibility, so crawlers actually received generic metadata. Keep that behavior; the signed-in browser can display the Agent title and icon after its authorized API request.
- Verify SSO and account callbacks, iframe access versus ordinary pages, generic previews without Agent-data leaks, incremental SSE delivery and uploads. Test missing resources and shell availability.
- Local checks: FastAPI route and metadata tests, SSO endpoint/redirect tests, Agent and embedded Workflow upload tests, and gateway checks for iframe headers, missing assets, API status preservation, and chat shell fallback.

## 3. Switch deployment artifacts

- Build a frontend image that serves static files with Nginx. Update Compose, Helm, Kubernetes and development instructions. Keep the existing external paths and API origin.
- Verify the built artifacts and proxy configuration, then exercise representative features in a deployed test environment before release. Rollback: restore the previous matched frontend/backend images and routing configuration. No database migration is required.
- Local checks: Compose configuration validation, Helm rendering with and without the built-in API, and Nginx syntax checks. A browser run against a matching frontend/backend deployment is required before declaring end-to-end parity.
