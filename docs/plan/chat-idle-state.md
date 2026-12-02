# Check conversation state without downloading history

Idle Agent Chat and embedded Agent Chat check for updates every three seconds. Return only the conversation update timestamp and active run ID on these checks. Fetch history on entry, explicit reconnect, detected changes, or existing run recovery paths. An external run that starts and finishes between checks can still be noticed through the update timestamp.

1. Add a conversation state endpoint beside the existing detail route. Share ownership, credential and run filters with the detail route. Keep the existing history response unchanged. Test idle, active, terminal and unauthorized cases without reading messages from the state handler.
2. Wire the platform and embedded clients to the new endpoint. Compare state against the last loaded history for the same conversation; keep existing SSE and stale-response guards. Test repeated unchanged checks, a completed external update, active run discovery and switching while a check is pending.

No data migration. Deploy the backend before the frontend. To roll back, restore the old frontend first; the old history endpoint remains available.
