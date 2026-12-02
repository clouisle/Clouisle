# Vite development server on the LAN

To test on another device, listen on the LAN explicitly. Use this only on a trusted network:

```sh
bun run --cwd frontend dev --host 0.0.0.0
```

Open `http://<development-machine-ip>:3000` from the other device. For a custom hostname, set `DEV_ALLOWED_ORIGINS` to the allowed hostnames (no scheme or port) and restart the server:

```sh
DEV_ALLOWED_ORIGINS=my-mac.local bun run --cwd frontend dev --host 0.0.0.0
```

## API requests

The browser sends `/api/*` to the same origin as the page. Vite forwards these requests to `BACKEND_INTERNAL_URL` (default `http://localhost:8000`). Keep FastAPI private; configure `BACKEND_CORS_ORIGINS` only if FastAPI rejects the LAN origin on forwarded requests or if you intentionally call it from a different browser origin.
