"""Read-only checks shared by the department preflight and invoice tools."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from fakturownia_client import AsyncFakturowniaClient, Invoice
from mcp.server.fastmcp.exceptions import ToolError

from fakturownia_mcp.errors import api_call
from fakturownia_mcp.schemas import InvoicePreflight

# https://github.com/fakturownia/API/blob/master/KSeF.md
# gov_save_and_send is an opt-in. Omitting it does not disable account automation.
CREATE_ONLY_BLOCK = (
    "Create-only unavailable: the API cannot guarantee suppression of automatic or "
    "queued KSeF submission and email at save time. No invoice created. "
    "Stop for manual review. Do not retry with weaker settings."
)


def invoice_ui_base(client: AsyncFakturowniaClient) -> str:
    """Use only the configured account host and numeric ID, never a public share URL."""
    origin = urlsplit(client.base_url)
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.username is not None
        or origin.query
        or origin.fragment
    ):
        raise ToolError("Invalid invoice UI origin. Verify the account domain before creating.")
    return f"https://{origin.netloc}/invoices"


def delivery_snapshot(invoice: Invoice) -> dict[str, Any]:
    """A read is evidence about this moment only, never a no-delivery guarantee."""
    data = invoice.model_dump(mode="json")
    return {
        "gov_status": data.get("gov_status"),
        "gov_status_reported": "gov_status" in data,
        "gov_id": data.get("gov_id"),
        "gov_send_date": data.get("gov_send_date"),
        "email_delivery": "unknown",
        "no_delivery_guaranteed": False,
    }


async def monthly_candidates(
    client: AsyncFakturowniaClient,
    department_id: int,
    client_id: int,
    issue_date: str | None,
    kind: str,
) -> list[dict[str, Any]]:
    """Check the entire issue month. Treat missing department data as a potential match."""
    start = end = None
    if issue_date is not None:
        day = date.fromisoformat(issue_date)
        start = day.replace(day=1).isoformat()
        end = day.replace(day=monthrange(day.year, day.month)[1]).isoformat()
    matches = []
    async for invoice in client.iter_invoices(
        client_id=client_id,
        income=True,
        kind=kind,
        period="this_month" if start is None else "more",
        date_from=start,
        date_to=end,
    ):
        dept = getattr(invoice, "department_id", None)
        if (
            dept is not None
            and str(dept).isdecimal()
            and int(dept) > 0
            and int(dept) != department_id
        ):
            continue
        matches.append({"id": invoice.id, "number": invoice.number, "department_id": dept})
    return matches


async def preflight(
    client: AsyncFakturowniaClient, department_id: int, request: InvoicePreflight
) -> dict[str, Any]:
    buyer = await api_call(client.get_client(request.client_id))
    if buyer.id != request.client_id:
        raise ToolError("Client lookup returned an unexpected id.")
    if request.product_id is not None:
        product = await api_call(client.get_product(request.product_id))
        if product.id != request.product_id or getattr(product, "disabled", False):
            raise ToolError("Product is unavailable or returned an unexpected id.")
    candidates = await api_call(
        monthly_candidates(client, department_id, request.client_id, request.issue_date, "vat")
    )
    return {
        **request.model_dump(exclude_none=True),
        "department_id": department_id,
        "possible_duplicates": candidates,
        "create_only_allowed": False,
        "reason": CREATE_ONLY_BLOCK,
    }
