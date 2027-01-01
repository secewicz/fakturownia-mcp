"""No live account. Exercise FastMCP, the pinned client and the outgoing HTTP requests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from fakturownia_client import AsyncFakturowniaClient
from mcp.shared.memory import create_connected_server_and_client_session as client_session

from fakturownia_mcp import config
from fakturownia_mcp.server import mcp
from tests.conftest import RECORDED, call_tool, elicitation_cb, result_text

DEPT = 106
LABEL = "Rental A"
MONTHLY = {
    "department_id": DEPT,
    "client_id": 5,
    "issue_date": "2026-02-01",
    "payment_to": "2026-02-10",
    "payment_type": "transfer",
    "exempt_tax_kind": "owner-provided fixture basis",
    "currency": "PLN",
    "positions": [
        {
            "product_id": 9,
            "name": LABEL,
            "quantity": 1,
            "quantity_unit": "mc",
            "total_price_gross": "2800.00",
            "tax": "zw",
        }
    ],
}


@pytest.fixture
async def rental() -> AsyncIterator[list[dict]]:
    saved: list[dict] = []

    def respond(request: httpx.Request) -> httpx.Response:
        RECORDED.append(request)
        path = request.url.path
        if request.method == "POST":
            assert path == "/invoices.json" and not request.url.query
            body = json.loads(request.content)
            assert body == {"invoice": {"kind": "vat", **MONTHLY}}
            saved.append(
                {
                    **body["invoice"],
                    "id": 87,
                    "number": "A/02/1",
                    "token": "private-token",
                    "gov_status": None,
                }
            )
            return httpx.Response(201, json=saved[-1])
        assert request.method == "GET"
        if path == "/invoices.json":
            page = int(request.url.params["page"])
            return httpx.Response(200, json=saved[(page - 1) * 100 : page * 100])
        if path == "/invoices/87.json":
            assert not request.url.query
            return httpx.Response(200, json=saved[-1])
        records = {
            f"/departments/{DEPT}.json": {"id": DEPT, "shortcut": LABEL, "token": "secret"},
            "/clients/5.json": {"id": 5},
            "/products/9.json": {"id": 9},
        }
        return httpx.Response(200, json=records[path])

    async with AsyncFakturowniaClient(
        "example", "mock", max_retries=0, transport=httpx.MockTransport(respond)
    ) as client:
        config.set_client(client)
        yield saved


async def test_visible_schema_and_preflight(rental):
    async with client_session(mcp._mcp_server) as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
    schema = tools["create_invoice"].inputSchema
    assert {"type": "integer", "exclusiveMinimum": 0} in schema["properties"]["department_id"][
        "anyOf"
    ]
    assert schema["properties"]["create_only"]["default"] is True
    assert "quantity_unit" in schema["$defs"]["PositionInput"]["properties"]
    assert tools["get_department"].annotations.readOnlyHint
    result = await call_tool(
        "get_department",
        {
            "department_id": DEPT,
            "invoice_preflight": {
                "client_id": 5,
                "issue_date": MONTHLY["issue_date"],
                "product_id": 9,
            },
        },
    )
    assert not result.isError, result_text(result)
    assert result.structuredContent["shortcut"] == LABEL
    assert "secret" not in result_text(result)
    check = result.structuredContent["invoice_preflight"]
    assert check["create_only_allowed"] is False
    assert check["possible_duplicates"] == []
    assert all(r.method == "GET" for r in RECORDED)
    params = RECORDED[-1].url.params
    assert params["client_id"] == "5" and params["income"] == "yes"
    assert params["date_from"] == "2026-02-01" and params["date_to"] == "2026-02-28"


@pytest.mark.parametrize(
    "options", [{}, {"create_only": True}, {"create_only": True, "confirm": True}]
)
async def test_no_delivery_fails_before_approval_or_request(options, monkeypatch):
    monkeypatch.setenv("FAKTUROWNIA_SKIP_CONFIRM", "1")
    result = await call_tool("create_invoice", {**MONTHLY, **options})
    assert result.isError and "queued KSeF" in result_text(result)
    assert not RECORDED


@pytest.mark.parametrize(
    "changes",
    [
        {"department_id": 0},
        {"department_id": -2},
        {"department_id": True},
        {"exempt_tax_kind": None},
        {"create_only": None},
    ],
)
async def test_invalid_rental_never_writes(changes):
    result = await call_tool(
        "create_invoice", {**MONTHLY, "create_only": False, "confirm": True, **changes}
    )
    assert result.isError and not RECORDED


async def test_account_defaults_require_approval_and_single_atomic_post(rental):
    args = {**MONTHLY, "create_only": False}
    prompt = await call_tool("create_invoice", args)
    assert prompt.isError and "CONFIRMATION REQUIRED" in result_text(prompt)
    assert all(v in result_text(prompt) for v in (str(DEPT), "KSeF", "transfer", "2800.00", "mc"))
    assert not RECORDED
    created = await call_tool("create_invoice", args, elicitation_callback=elicitation_cb())
    assert not created.isError, result_text(created)
    summary = created.structuredContent
    assert (summary["id"], summary["number"], summary["department_id"]) == (87, "A/02/1", DEPT)
    assert summary["ui_url"] == "https://example.fakturownia.pl/invoices/87"
    assert [r.method for r in RECORDED] == ["GET", "POST"]
    verify = await call_tool("get_invoice", {"invoice_id": 87})
    assert not verify.isError
    assert verify.structuredContent["ui_url"] == summary["ui_url"]
    assert verify.structuredContent["positions"][0]["quantity_unit"] == "mc"
    assert verify.structuredContent["department_id"] == DEPT
    assert "private-token" not in result_text(verify)
    assert verify.structuredContent["delivery"]["gov_status_reported"] is True
    assert verify.structuredContent["delivery"]["no_delivery_guaranteed"] is False
    repeated = await call_tool("create_invoice", args, elicitation_callback=elicitation_cb())
    assert repeated.isError and "duplicate" in result_text(repeated)
    assert len(rental) == 1
    assert sum(r.method != "GET" for r in RECORDED) == 1


@pytest.mark.parametrize("status", ["processing", "ok", "demo_processing", "send_error"])
async def test_status_is_passive_even_when_queued(rental, status):
    rental.append({"id": 87, "gov_status": status})
    result = await call_tool("get_invoice", {"invoice_id": 87})
    assert result.structuredContent["delivery"]["gov_status"] == status
    assert result.structuredContent["delivery"]["email_delivery"] == "unknown"
    assert [(r.method, r.url.path, r.url.query) for r in RECORDED] == [
        ("GET", "/invoices/87.json", b"")
    ]


async def test_duplicate_on_second_page_with_unknown_department_blocks_post(rental):
    rental.extend({"id": i + 1, "department_id": DEPT + 1} for i in range(100))
    rental.append({"id": 101})
    result = await call_tool("create_invoice", {**MONTHLY, "create_only": False, "confirm": True})
    assert result.isError and "101" in result_text(result)
    assert [r.method for r in RECORDED] == ["GET", "GET"]


@pytest.mark.parametrize("failure", ["timeout", "503"])
async def test_ambiguous_create_not_retried(monkeypatch, failure):
    def fail(request):
        RECORDED.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[])
        if failure == "timeout":
            raise httpx.ReadTimeout("mock")
        return httpx.Response(503, json={})

    def test_client(domain, token, **kwargs):
        return AsyncFakturowniaClient(domain, token, transport=httpx.MockTransport(fail), **kwargs)

    config.set_client(None)
    monkeypatch.setenv("FAKTUROWNIA_DOMAIN", "example")
    monkeypatch.setenv("FAKTUROWNIA_API_TOKEN", "mock")
    monkeypatch.setattr(config, "AsyncFakturowniaClient", test_client)
    result = await call_tool("create_invoice", {**MONTHLY, "create_only": False, "confirm": True})
    assert result.isError and "Do not retry" in result_text(result)
    assert [r.method for r in RECORDED] == ["GET", "POST"]
