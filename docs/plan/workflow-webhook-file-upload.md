# Workflow webhook file upload

- [ ] Add multipart `file` upload under the webhook URL, with the same API key, published status, trigger and run-policy checks as execution. Reuse the existing upload size/type checks and storage.
- [ ] Resolve uploaded URLs from webhook input values, verify exact API key/workflow ownership and bind assets to the run before dispatch. Preserve existing JSON inputs and non-managed URLs.
- [ ] Add the API-page entry, request/response and upload-to-trigger examples, plus API reference and changelog.
- [ ] Run focused route, asset authorization and API page tests. Verify invalid credentials and cross-key/workflow URLs fail before storage or dispatch. No schema migration; revert the endpoint and docs together if needed.

Delivered: upload, attachment authorization, and API documentation. Verification: 174 backend tests, five frontend tests, Ruff, ESLint and translation checks passed. No live storage or browser run.
