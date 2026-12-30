# n8n reference

n8n-specific notes: routing through Traefik, workflow export and import, building workflows with Claude, and credentials.
Setup lives in [repo-setup.md](repo-setup.md); bring-up and MCP in [dev-env-setup.md](dev-env-setup.md).

---

## Traefik Explained

Traefik is a reverse proxy that sits in front of n8n. In this setup it does one thing:
route HTTP requests on port 80 to n8n's internal port 5678.

```
You → http://localhost:80 → Traefik → n8n:5678
```

**Why use it instead of exposing n8n directly?**
- Cleaner URLs (no port number)
- Adds a standard HTTP layer that's easy to extend (rate limiting, auth middleware, etc.)
- Drop-in upgrade path to HTTPS — just uncomment the production block

**Traefik dashboard:** Open **http://localhost:8080** to see all registered routes and
service health. Useful for debugging if n8n isn't loading.

### Upgrading to HTTPS (production)

When you're ready to expose n8n on a real domain with SSL:

1. Point your domain (e.g. `n8n.yourdomain.com`) at this machine
2. Open ports 80 and 443 in your firewall
3. In `stacks/n8n/.env`, set:
   ```
   DOMAIN_NAME=yourdomain.com
   SUBDOMAIN=n8n
   SSL_EMAIL=you@yourdomain.com
   ```
4. In `stacks/n8n/compose.yaml`, follow the `PRODUCTION ONLY` comments:
   - Uncomment the `websecure` entrypoint and `certificatesresolvers` lines in the Traefik command
   - Uncomment port `443:443`
   - In the n8n labels, replace the local HTTP labels with the HTTPS ones
   - Update `N8N_HOST`, `N8N_PROTOCOL`, and `WEBHOOK_URL` env vars

---

## Workflow Export / Import

Workflows live in the PostgreSQL database at runtime. Export them to `workflows/` as
JSON files so they can be committed to git.

```bash
# Export all workflows → workflows/
./scripts/export-workflows.sh

# Import workflows from workflows/ → n8n
./scripts/import-workflows.sh
```

Each workflow becomes a separate `.json` file named after the workflow ID. These files
are human-readable and diff-friendly — you can review changes with `git diff`.

> **Note:** Credentials are stored encrypted in the database and are **not** included
> in exported workflow JSON. When importing on a fresh instance, you'll need to
> re-enter credentials in n8n's credential manager.

---

## Using Claude to Build Workflows

With the MCP servers connected (see [MCP setup](dev-env-setup.md#mcp-setup)) and n8n-skills installed, Claude can:

- Search for nodes by capability and validate configs (`search_nodes`, `validate_node`)
- Build, update, validate, test and autofix workflows (`n8n_create_workflow`, `n8n_update_partial_workflow`, `n8n_validate_workflow`, `n8n_test_workflow`, `n8n_autofix_workflow`) on `n8n-community`
- Check execution history (`n8n_executions`) on `n8n-community`
- Find templates and node docs (`search_templates`, `get_node`) on `n8n-community`
- Find, read and run deployed workflows (`search_workflows`, `get_workflow_details`, `execute_workflow`) on `n8n-mcp`, which cannot build them

**Workflow development loop:**
1. Describe the workflow to Claude
2. Claude searches for relevant nodes and templates
3. Claude builds and pushes the workflow via `n8n-community` (or the REST API)
4. Validate and test in the n8n UI
5. Export with `./scripts/export-workflows.sh` and commit

---

## GitLab Credentials

Store credentials in n8n's built-in credential manager (**Credentials** in the left sidebar),
not in environment variables or workflow nodes.

| Service  | Credential type         | What you need                              |
|----------|-------------------------|--------------------------------------------|
| GitLab   | HTTP Header Auth        | `PRIVATE-TOKEN: <your-pat>`                |
| Slack    | OAuth2 or Webhook URL   | Incoming webhook URL                       |

The factory reads JIRA through `acli` in its own service, with no n8n credential: see [the JIRA tracker](../../python/jira_tracker/README.md).
GitLab PATs: Profile → Access Tokens → create with `api` scope

---
