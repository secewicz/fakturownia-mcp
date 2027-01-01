# fakturownia-mcp

[![Release](https://img.shields.io/github/v/release/secewicz/fakturownia-mcp)](https://github.com/secewicz/fakturownia-mcp/releases/latest)
[![CI](https://github.com/secewicz/fakturownia-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/secewicz/fakturownia-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Unofficial** MCP (Model Context Protocol) server exposing a
[Fakturownia](https://fakturownia.pl) (InvoiceOcean) account as tools for
Claude and other MCP clients: invoices, clients, products, payments, recurring
definitions, price lists, warehouse records and stock movements, categories,
departments, issuers, bank accounts, and webhooks.

> This is a community-maintained project. It is not affiliated with, endorsed
> by, or sponsored by Fakturownia sp. z o.o. or InvoiceOcean. "Fakturownia"
> and "InvoiceOcean" are trademarks of their respective owner, used here only
> to indicate compatibility. InvoiceOcean users: pass your full
> `*.invoiceocean.com` domain as `FAKTUROWNIA_DOMAIN`, or install the
> `invoiceocean-mcp` alias included in each GitHub release.

Built on the reviewed [`fakturownia-client`](https://github.com/secewicz/fakturownia-client/releases) release —
the API token is sent only in the `Authorization: Bearer` header, never in URLs.
All tools are `async`, and every write goes through an approval gate.

There is deliberately **no invoice-delete tool** (destructive on financial records);
use `change_invoice_status` instead.

## Compatible platforms

Fakturownia runs the same API under several regional brands — this server
works with all of them; just pass your full account domain:

| Platform | Region | Example `FAKTUROWNIA_DOMAIN` |
|---|---|---|
| fakturownia.pl | Poland | `mycompany` or `mycompany.fakturownia.pl` |
| invoiceocean.com | Global / USA | `mycompany.invoiceocean.com` |
| invoiceocean.de | Germany | `mycompany.invoiceocean.de` |
| vosfactures.fr | France | `mycompany.vosfactures.fr` |
| bitfactura.es | Spain | `mycompany.bitfactura.es` |

A bare account name defaults to `.fakturownia.pl`; any value containing a
dot is used as-is.

## Configuration

Two required environment variables (from your account settings, Integration
section — in Fakturownia: *Ustawienia → Ustawienia konta → Integracja*).
Every variable also accepts the `INVOICEOCEAN_` prefix (e.g.
`INVOICEOCEAN_DOMAIN`); the `FAKTUROWNIA_` form wins when both are set:

| Variable | Required | Meaning |
|---|---|---|
| `FAKTUROWNIA_DOMAIN` | yes | Account subdomain: `mycompany`, `mycompany.fakturownia.pl` and the full URL all work |
| `FAKTUROWNIA_API_TOKEN` | yes | API authorization code (kept out of URLs and logs) |
| `FAKTUROWNIA_SKIP_CONFIRM` | no | `1` disables the write-approval dialog (for automation or clients without elicitation) |
| `FAKTUROWNIA_TIMEOUT` | no | HTTP timeout in seconds (default 30) |
| `FAKTUROWNIA_DOWNLOAD_DIR` | no | Directory PDF downloads are confined to (default `~/Downloads`); paths outside it are rejected and existing files are never overwritten |

## Setup

### Claude Code

Claude Code configures MCP servers with `claude mcp add` (it does not install
`.mcpb` bundles — those are for the desktop app). This runs the exact same
server the bundle ships:

```bash
claude mcp add fakturownia \
  -e FAKTUROWNIA_DOMAIN=mycompany \
  -e FAKTUROWNIA_API_TOKEN=... \
  -- uvx --from git+https://github.com/secewicz/fakturownia-mcp.git@v0.4.1 fakturownia-mcp
```

Scope tip: add `--scope user` to make the server available in every project;
verify with `/mcp` inside a session. If you already use the manual Claude
Desktop config below, `claude mcp add-from-claude-desktop` can import it.

### Claude Desktop — one-click install (.mcpb)

1. Download `fakturownia-mcp-X.Y.Z.mcpb` from the
   [latest GitHub release](https://github.com/secewicz/fakturownia-mcp/releases/latest).
2. Double-click the file — or open **Settings → Extensions** in Claude
   Desktop and drag the file onto the *"Drag .MCPB or .DXT files here to
   install"* area.
3. Fill in the install dialog (also available later under **Configure**):
   *Account domain* and *API token* are required — the token field is masked
   and stored securely by the app, never written to a plain-text config file;
   *PDF download directory* defaults to `~/Downloads`.
4. Under **Tool permissions** you can choose when Claude may use the tools;
   writes additionally go through this server's own approval flow.

Requires [uv](https://docs.astral.sh/uv/) on the machine. The bundle resolves
the exact reviewed GitHub release tag declared in its dependency metadata.

### Claude Desktop — manual (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "fakturownia": {
      "command": "/Users/you/.local/bin/uvx",
      "args": ["--from", "git+https://github.com/secewicz/fakturownia-mcp.git@v0.4.1", "fakturownia-mcp"],
      "env": {
        "FAKTUROWNIA_DOMAIN": "mycompany",
        "FAKTUROWNIA_API_TOKEN": "..."
      }
    }
  }
}
```

### Any other MCP client / no uv

The server speaks MCP over **stdio**. Any of these commands starts it:

```bash
uvx --from git+https://github.com/secewicz/fakturownia-mcp.git@v0.4.1 fakturownia-mcp
uv tool install git+https://github.com/secewicz/fakturownia-mcp.git@v0.4.1
python -m fakturownia_mcp            # after uv tool install
```

### MCP Inspector (interactive testing)

```bash
npx @modelcontextprotocol/inspector \
  -e FAKTUROWNIA_DOMAIN=... -e FAKTUROWNIA_API_TOKEN=... \
  uvx --from git+https://github.com/secewicz/fakturownia-mcp.git@v0.4.1 fakturownia-mcp
```

## Monthly invoices and manual review

**Breaking safety default.** `create_invoice` defaults to `create_only=true`.
This requires a guarantee that saving cannot send or queue the invoice for KSeF
or email. The [KSeF API guide](https://github.com/fakturownia/API/blob/master/KSeF.md)
documents account-wide automation and an explicit send request. It does not
document an atomic per-invoice opt-out from that automation. Omitting a send
flag, a prior UI check and a later null status cannot supply that guarantee.
The MCP therefore refuses this mode before approval or network access, even
with confirmation or skip-confirm enabled. Stop for owner review. Never retry
a blocked request with weaker settings.

1. Select the seller by `list_departments` shortcut and numeric id. Use
   `get_department(department_id=106, invoice_preflight={"client_id": 5,
   "product_id": 9, "issue_date": "2026-02-01"})` to read the department,
   check the linked client and optional product, and find potential duplicate
   VAT invoices. Inspect the seller, account and numbering pattern. The returned
   `invoice_preflight.create_only_allowed` is currently false.
2. For workflows that explicitly authorize account automation, the existing
   standard creation path requires `create_only=false` and the usual approval.
   This is unsuitable for manual-only submission. Supply `department_id` at
   creation. The [invoice API](https://github.com/fakturownia/API#faktury)
   resolves the seller on that POST. Use `client_id`, `payment_type` (e.g.
   `transfer`), `currency`, and the account's `exempt_tax_kind` for `zw`.
   Confirm the exemption basis with the owner and check the account supports it.
   Line items accept `product_id`, `name`, `quantity`, `quantity_unit`, `tax`,
   and `price_net` or `total_price_gross`. No second update or email is issued.
3. For a department and linked client, standard creation checks all pages of
   sales invoices of the same kind and issue month (current month by default).
   Any matching or unknown department blocks the POST. This conservative check
   can flag separate sales. The check and write are serialized in one process,
   not across clients. There is no distributed idempotency guarantee. On an
   ambiguous result, reconcile with `list_invoices` before any further action.
4. Use the returned `id`, `number` and `ui_url` (requires login). Verify the
   department, seller, bank account, series, amounts and positions via
   `get_invoice(invoice_id=...)`. Its `delivery` snapshot reports KSeF fields
   when present. `processing` means queued. Missing fields are unknown. Email
   delivery cannot be inferred from payment status. The owner submits manually
   in Fakturownia. Email requires a separate explicit `send_invoice_by_email`.

## Tools

| Tool | Description |
|---|---|
| `list_invoices` | Search sales or **cost/expense** invoices; use `period="all"` and paginate for full history, and `include_positions=true` to return every line item |
| `get_invoice` | Full invoice with positions, authenticated UI link and delivery snapshot |
| `create_invoice` 🔒 | Issue an invoice with typed seller department and line items. The default create-only mode currently refuses writes (see below). |
| `update_invoice` 🔒 | Partial update, e.g. `{"buyer_email": "x@y.pl"}`; prefer the dedicated approval-status tool for cost workflow changes |
| `change_invoice_status` 🔒 | `issued` / `sent` / `paid` / `partial` / `rejected` |
| `change_cost_invoice_approval_status` 🔒 | Cost invoices only: `received` (otrzymana), `accepted` (zatwierdzona), or `rejected` (odrzucona) |
| `download_invoice_pdf` | Saves the PDF to disk (default `~/Downloads/faktura-<number>.pdf`) |
| `send_invoice_by_email` 🔒 | E-mails the invoice PDF to the buyer or given recipients (max 5, plus CC); sends immediately |
| `list_payments` | Banking payments with amounts; `include_invoices=true` embeds the settled invoices |
| `create_payment` 🔒 | Record incoming money and settle one invoice (`invoice_id`) or several (`invoice_ids`, in order) |
| `delete_payment` 🔒 | Remove a mistakenly recorded payment (irreversible) |
| `list_clients` / `get_client` | Search contractors by name, tax id (NIP), e-mail |
| `create_client` 🔒 / `update_client` 🔒 / `delete_client` 🔒 | Contractor management |
| `list_products` / `get_product` / `create_product` 🔒 / `update_product` 🔒 | Product management |
| `list_recurrings` / `get_recurring` | Recurring invoice definitions |
| `list_price_lists` / `get_price_list` | Configured price lists |
| `list_warehouses` / `get_warehouse` | Warehouse records |
| `list_warehouse_documents` / `get_warehouse_document` | Warehouse document headers and details |
| `list_warehouse_actions` | Filter stock movements by warehouse, kind, product, date, or warehouse document |
| `list_categories` / `get_category` | Account categories |
| `list_departments` / `get_department` | Account departments |
| `list_issuers` / `get_issuer` | Invoice issuers |
| `list_bank_accounts` / `get_bank_account` | Configured bank accounts |
| `list_webhooks` / `get_webhook` | Redacted webhook registrations |

Parameters are fully typed (Pydantic) — date patterns, pagination limits and
status enums are enforced in the tool JSON Schema before any API call.

Example prompts once connected:

- *"List my unpaid invoices from this month"*
- *"Show my expenses from June"* → `list_invoices(income=false, ...)`
- *"Show all cost positions"* → `list_invoices(period="all", income=false, include_positions=true)` and paginate
- *"Mark cost invoice 123 as approved"* → guarded `change_cost_invoice_approval_status(..., approval_status="accepted")`
- *"Issue a VAT invoice for ACME for 'Consulting', 1000 zł net"* → approval dialog → created
- *"A 500 zł transfer arrived for invoice 12/2026"* → `create_payment` (records money, settles the invoice)
- *"E-mail invoice 12/2026 to the client"* → approval dialog with recipients → sent
- *"Download the PDF of my latest invoice"*

The server also ships two reusable **MCP prompts** (slash-command style in
clients that support them): `monthly_summary` (revenue/costs/unpaid/payments
for a month) and `chase_unpaid` (overdue invoices + drafted reminders,
nothing sent without approval).

## Approval gate for writes (🔒)

Every mutating tool asks for confirmation via **MCP elicitation** before
touching the API — clients with elicitation support (Claude Code, MCP
Inspector) show a native approval dialog describing the exact operation
(e.g. *"create vat invoice for ACME with positions: Consulting"*).
Declining aborts the call before any request is sent.

Clients without elicitation support (e.g. Claude Desktop) fall back to
**two-phase confirmation**: the first call is rejected with instructions, the
assistant asks you in conversation, and only a repeated call with
`confirm=true` executes. On dialog-capable clients `confirm=true` does NOT
bypass the dialog. `FAKTUROWNIA_SKIP_CONFIRM=1` disables the gate entirely
for trusted automation.

## Troubleshooting

- **"command not found" in Claude Desktop** — GUI apps don't inherit your
  shell's `PATH`; use the full path to `uvx` (`which uvx`).
- **"Missing environment variables" tool error** — the server starts without
  credentials and validates them on first use; check both env vars in your
  client config.
- **HTTP 401 on every call** — wrong `FAKTUROWNIA_API_TOKEN` or wrong account
  subdomain in `FAKTUROWNIA_DOMAIN`.
- **A new release doesn't show up** — `uvx` caches installs; repeat the
  GitHub-tag command with `--refresh`, keeping the exact reviewed tag.
- **Product price update seems ignored** — Fakturownia quirk: send `price_net`
  and `price_gross` together; a lone `price_net` is ignored by the API.

## License

MIT
