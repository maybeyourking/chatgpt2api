# VPS v2 Staging

Source: basketikun/chatgpt2api v2.1.0, d26fcb98ea0f15b73ef19ac753bacf0344ce33b2.
Branch: deploy/v2-with-legacy.
Directory: /home/chatgpt2api-v2.

Run `docker compose -f docker-compose.vps.yml up -d` in this directory.
The new service listens on 127.0.0.1:3001 and reuses the existing
chatgpt2api_default proxy network. Its image is pinned by digest.
The administrator key is preserved in the private, gitignored config.yaml.
JSON syntax in config.yaml is valid YAML and is accepted by the application.

Legacy service: /home/chatgpt2api, container chatgpt2api-warp, port 3000.
Existing registration functionality remains in that service.
The public reverse proxy continues pointing to the legacy service.

Rollback snapshot: /home/chatgpt2api-backups/pre-v2-20261202.
Legacy image retained as chatgpt2api:rollback-pre-v2-20261202.

The v2 database is independent. Legacy accounts are copied as disabled
staging records so the new scheduler does not refresh the same credentials
as the old service. Re-snapshot current credentials at cutover before
enabling accounts in v2 and handing off their refresh responsibility.
The preparation script refuses to overwrite existing configuration or accounts.

Legacy user API keys are hashes; v2 requires plaintext keys. They cannot
be recovered from the old database. Recreate user keys with known values
before moving existing clients. Do not import hashes as API keys.

Legacy image files, task history and logs remain in the legacy directory
and backup. Their database records are not migrated by this setup.
The custom frontend and registration controls are not ported into v2.

Before public cutover, verify authorized business requests and user keys,
plan access to legacy image URLs, and then switch only this site's proxy
upstream from 127.0.0.1:3000 to 127.0.0.1:3001. Validate nginx configuration
before reloading. Roll back by restoring the previous proxy upstream.

No Git commits or pushes are performed during staging.
