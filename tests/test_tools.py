import json
from pathlib import Path

import pytest

from fakturownia_mcp import config
from fakturownia_mcp.config import ConfigError
from tests.conftest import (
    RECORDED,
    call_tool,
    elicitation_cb,
    last_request_params,
    result_text,
    tool_fn,
)

APPROVE = elicitation_cb()

# -- read tools (no approval gate) --------------------------------------------


async def test_list_invoices_returns_summaries_with_paging() -> None:
    result = await tool_fn("list_invoices")(period="this_month", per_page=25)

    assert result["page"] == 1
    assert result["has_more"] is False  # 1 item < per_page
    (summary,) = result["invoices"]
    assert summary["number"] == "2026/07/01"
    assert summary["buyer_name"] == "ACME Sp. z o.o."
    assert summary["approval_status"] == "received"
    assert "positions" not in summary  # summaries stay small
    assert "token" not in summary


async def test_list_invoices_income_false_passes_income_no() -> None:
    await tool_fn("list_invoices")(income=False)

    assert last_request_params("/invoices.json")["income"] == "no"


@pytest.mark.parametrize("order", ["issue_date", "issue_date.desc"])
async def test_list_invoices_can_include_positions_across_all_costs(order: str) -> None:
    result = await tool_fn("list_invoices")(
        period="all", income=False, include_positions=True, order=order
    )

    params = last_request_params("/invoices.json")
    assert params["period"] == "all"
    assert params["income"] == "no"
    assert params["include_positions"] == "true"
    assert params["order"] == order
    (summary,) = result["invoices"]
    assert summary["approval_status"] == "received"
    assert summary["positions"] == [
        {
            "id": 11,
            "name": "Consulting",
            "quantity": "2.0",
            "tax": "23",
            "price_net": "50.0",
            "total_price_net": "100.0",
            "total_price_gross": "123.0",
        }
    ]


async def test_list_invoices_rejects_unknown_order_value() -> None:
    result = await call_tool("list_invoices", {"order": "issue_date_desc"})

    assert result.isError
    assert not RECORDED


async def test_has_more_true_on_full_page() -> None:
    result = await tool_fn("list_invoices")(per_page=1)

    assert result["has_more"] is True


async def test_get_invoice_full_record_redacts_secrets() -> None:
    invoice = await tool_fn("get_invoice")(invoice_id=1)

    assert invoice["id"] == 1
    assert invoice["price_gross"] == "123.0"
    assert "token" not in invoice
    assert "view_url" not in invoice


async def test_get_client_redacts_secrets() -> None:
    record = await tool_fn("get_client")(client_id=5)

    assert record["id"] == 5
    assert "token" not in record
    assert "panel_url" not in record


async def test_read_tools_never_elicit() -> None:
    for name, args in [
        ("list_invoices", {}),
        ("get_invoice", {"invoice_id": 1}),
        ("list_clients", {}),
        ("get_client", {"client_id": 5}),
        ("list_products", {}),
        ("get_product", {"product_id": 9}),
    ]:
        result = await call_tool(name, args)  # session with NO elicitation support
        assert not result.isError, f"{name} should not require elicitation"


# -- PDF download: confined writes ---------------------------------------------


async def test_download_pdf_default_path_in_download_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(config.ENV_DOWNLOAD_DIR, str(tmp_path))

    result = await tool_fn("download_invoice_pdf")(invoice_id=1)

    assert result["path"] == str(tmp_path / "faktura-2026-07-01.pdf")
    assert Path(result["path"]).read_bytes().startswith(b"%PDF")


async def test_download_pdf_never_overwrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(config.ENV_DOWNLOAD_DIR, str(tmp_path))
    (tmp_path / "faktura-2026-07-01.pdf").write_bytes(b"old")

    result = await tool_fn("download_invoice_pdf")(invoice_id=1)

    assert result["path"] == str(tmp_path / "faktura-2026-07-01-1.pdf")
    assert (tmp_path / "faktura-2026-07-01.pdf").read_bytes() == b"old"


async def test_download_pdf_rejects_path_outside_download_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(config.ENV_DOWNLOAD_DIR, str(tmp_path / "allowed"))

    result = await call_tool(
        "download_invoice_pdf", {"invoice_id": 1, "output_path": "/etc/pwned.pdf"}
    )

    assert result.isError
    assert "download directory" in result_text(result)


async def test_download_pdf_relative_path_resolves_inside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(config.ENV_DOWNLOAD_DIR, str(tmp_path))

    result = await tool_fn("download_invoice_pdf")(invoice_id=1, output_path="sub/inv.pdf")

    assert result["path"] == str(tmp_path / "sub" / "inv.pdf")


# -- payments -------------------------------------------------------------------


async def test_list_payments_summaries() -> None:
    result = await tool_fn("list_payments")()

    (payment,) = result["payments"]
    assert payment["price"] == "123.0"
    assert payment["invoice_id"] == 1
    assert "invoices" not in payment  # not embedded unless asked for
    assert result["has_more"] is False


async def test_list_payments_include_invoices_param() -> None:
    await tool_fn("list_payments")(include_invoices=True)

    assert last_request_params("/banking/payments.json")["include"] == "invoices"


async def test_create_payment_approved_and_wrapped() -> None:
    result = await call_tool(
        "create_payment",
        {"price": 500.0, "invoice_id": 1, "name": "Przelew mBank"},
        elicitation_callback=APPROVE,
    )

    assert not result.isError
    assert result.structuredContent["id"] == 77
    body = json.loads(next(r for r in RECORDED if r.url.path == "/banking/payments.json").content)
    assert body["banking_payment"]["price"] == 500.0
    assert body["banking_payment"]["kind"] == "api"


async def test_create_payment_dialog_shows_amount_and_invoice() -> None:
    captured: list[str] = []

    async def capturing_cb(context, params):  # noqa: ANN001, ANN202
        from mcp.types import ElicitResult

        captured.append(params.message)
        return ElicitResult(action="accept", content={"confirm": True})

    await call_tool(
        "create_payment", {"price": 500.0, "invoice_id": 1}, elicitation_callback=capturing_cb
    )

    assert "500.0" in captured[0]
    assert "invoice 1" in captured[0]


async def test_delete_payment_fetches_details_for_dialog() -> None:
    captured: list[str] = []

    async def capturing_cb(context, params):  # noqa: ANN001, ANN202
        from mcp.types import ElicitResult

        captured.append(params.message)
        return ElicitResult(action="accept", content={"confirm": True})

    result = await call_tool(
        "delete_payment", {"payment_id": 77}, elicitation_callback=capturing_cb
    )

    assert not result.isError
    assert result.structuredContent == {"deleted_payment_id": 77}
    assert "'Payment 001'" in captured[0]
    assert "123.0" in captured[0]


async def test_send_invoice_by_email_approved() -> None:
    result = await call_tool(
        "send_invoice_by_email",
        {"invoice_id": 1, "email_to": ["client@acme.pl"]},
        elicitation_callback=APPROVE,
    )

    assert not result.isError
    assert result.structuredContent["sent_to"] == ["client@acme.pl"]
    params = last_request_params("/invoices/1/send_by_email.json")
    assert params["email_to"] == "client@acme.pl"
    assert params["email_pdf"] == "true"


async def test_send_invoice_by_email_declined_sends_nothing() -> None:
    result = await call_tool(
        "send_invoice_by_email",
        {"invoice_id": 1},
        elicitation_callback=elicitation_cb(action="decline"),
    )

    assert result.isError
    assert not any(r.url.path == "/invoices/1/send_by_email.json" for r in RECORDED)


async def test_create_payment_rejects_both_invoice_id_and_invoice_ids() -> None:
    result = await call_tool(
        "create_payment",
        {"price": 500.0, "invoice_id": 1, "invoice_ids": [2, 3]},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert "not both" in result_text(result)
    assert "create_payment(price=500.0, invoice_id=123)" in result_text(result)
    assert not any(r.url.path == "/banking/payments.json" for r in RECORDED)  # no API call


async def test_create_payment_rejects_nonpositive_price_before_dialog() -> None:
    result = await call_tool("create_payment", {"price": "-5"}, elicitation_callback=APPROVE)

    assert result.isError
    assert not RECORDED


async def test_create_payment_accepts_string_price() -> None:
    result = await call_tool(
        "create_payment", {"price": "500.00", "invoice_id": 1}, elicitation_callback=APPROVE
    )

    assert not result.isError


async def test_create_invoice_requires_client_id_or_buyer_name() -> None:
    result = await call_tool(
        "create_invoice",
        {"positions": [{"name": "Usługa", "total_price_gross": 123.0}]},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert "client_id or buyer_name" in result_text(result)
    assert not RECORDED  # rejected before any dialog or API call


async def test_send_invoice_by_email_rejects_invalid_address_via_schema() -> None:
    result = await call_tool(
        "send_invoice_by_email",
        {"invoice_id": 1, "email_to": ["not-an-email"]},
        elicitation_callback=APPROVE,
    )

    assert result.isError


async def test_bad_calendar_date_rejected_by_schema() -> None:
    result = await call_tool("list_invoices", {"date_from": "2026-13-01"})

    assert result.isError


async def test_send_invoice_by_email_rejects_six_recipients_via_schema() -> None:
    result = await call_tool(
        "send_invoice_by_email",
        {"invoice_id": 1, "email_to": [f"user{i}@acme.pl" for i in range(6)]},
        elicitation_callback=APPROVE,
    )

    assert result.isError  # max_length=5 enforced in the tool schema


# -- write tools go through the elicitation approval gate ---------------------


async def test_create_invoice_executes_when_approved() -> None:
    result = await call_tool(
        "create_invoice",
        {
            "buyer_name": "ACME Sp. z o.o.",
            "create_only": False,
            "positions": [{"name": "Usługa", "total_price_gross": 123.0, "tax": 23}],
        },
        elicitation_callback=APPROVE,
    )

    assert not result.isError
    assert result.structuredContent["id"] == 2
    assert "token" not in result.structuredContent  # trimmed summary, not a full dump


async def test_create_invoice_private_person_without_tax_no() -> None:
    result = await call_tool(
        "create_invoice",
        {
            "kind": "vat",
            "create_only": False,
            "buyer_name": "Paweł Sajdak",
            "buyer_company": False,
            "buyer_first_name": "Paweł",
            "buyer_last_name": "Sajdak",
            "buyer_street": "Rozdziele 219",
            "buyer_post_code": "32-731",
            "buyer_city": "Rozdziele",
            "buyer_country": "PL",
            "positions": [{"name": "Oprawa dekoratorska", "total_price_gross": 7000.0}],
        },
        elicitation_callback=APPROVE,
    )

    assert not result.isError
    body = json.loads(next(r for r in RECORDED if r.url.path == "/invoices.json").content)
    invoice = body["invoice"]
    assert invoice["buyer_company"] is False
    assert invoice["buyer_first_name"] == "Paweł"
    assert invoice["buyer_last_name"] == "Sajdak"
    assert invoice["buyer_street"] == "Rozdziele 219"
    assert invoice["positions"][0]["name"] == "Oprawa dekoratorska"
    assert "buyer_tax_no" not in invoice


async def test_create_client_private_person_without_name_or_tax_no() -> None:
    result = await call_tool(
        "create_client",
        {
            "company": False,
            "first_name": "Paweł",
            "last_name": "Sajdak",
            "street": "Rozdziele 219",
            "post_code": "32-731",
            "city": "Rozdziele",
            "country": "PL",
        },
        elicitation_callback=APPROVE,
    )

    assert not result.isError
    body = json.loads(next(r for r in RECORDED if r.url.path == "/clients.json").content)
    client = body["client"]
    assert client["company"] is False
    assert client["first_name"] == "Paweł"
    assert client["last_name"] == "Sajdak"
    assert client["street"] == "Rozdziele 219"
    assert "name" not in client
    assert "tax_no" not in client


async def test_create_client_company_requires_name_before_dialog() -> None:
    result = await call_tool(
        "create_client",
        {"company": True},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert "name is required" in result_text(result)
    assert not RECORDED


async def test_create_client_private_person_requires_name_or_full_person_name() -> None:
    result = await call_tool(
        "create_client",
        {"company": False, "first_name": "Paweł"},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert "private-person client" in result_text(result)
    assert not RECORDED


async def test_create_invoice_declined_is_an_error() -> None:
    result = await call_tool(
        "create_invoice",
        {"buyer_name": "ACME Sp. z o.o.", "create_only": False},
        elicitation_callback=elicitation_cb(action="decline"),
    )

    assert result.isError
    assert "did not approve" in result_text(result)


@pytest.mark.parametrize("approval_status", ["received", "accepted", "rejected"])
async def test_change_cost_invoice_approval_status_updates_cost_invoice(
    approval_status: str,
) -> None:
    result = await call_tool(
        "change_cost_invoice_approval_status",
        {"invoice_id": 1, "approval_status": approval_status},
        elicitation_callback=APPROVE,
    )

    assert not result.isError
    assert result.structuredContent["approval_status"] == approval_status
    request = next(r for r in RECORDED if r.method == "PUT" and r.url.path == "/invoices/1.json")
    assert json.loads(request.content) == {"invoice": {"approval_status": approval_status}}


@pytest.mark.parametrize("invoice_id", [2, 3, 4])
async def test_change_cost_invoice_approval_status_fails_closed_without_cost_marker(
    invoice_id: int,
) -> None:
    result = await call_tool(
        "change_cost_invoice_approval_status",
        {"invoice_id": invoice_id, "approval_status": "rejected"},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert "cost invoice" in result_text(result)
    assert not any(r.method == "PUT" for r in RECORDED)


async def test_update_invoice_cannot_bypass_cost_approval_guard() -> None:
    result = await call_tool(
        "update_invoice",
        {"invoice_id": 2, "fields": {"approval_status": "accepted"}},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert "change_cost_invoice_approval_status" in result_text(result)
    assert not RECORDED


async def test_change_cost_invoice_approval_status_declined_sends_no_update() -> None:
    result = await call_tool(
        "change_cost_invoice_approval_status",
        {"invoice_id": 1, "approval_status": "rejected"},
        elicitation_callback=elicitation_cb(action="decline"),
    )

    assert result.isError
    assert not any(r.method == "PUT" for r in RECORDED)


async def test_change_cost_invoice_approval_status_rejects_unknown_value() -> None:
    result = await call_tool(
        "change_cost_invoice_approval_status",
        {"invoice_id": 1, "approval_status": "paid"},
        elicitation_callback=APPROVE,
    )

    assert result.isError
    assert not RECORDED


async def test_confirm_false_also_denies() -> None:
    result = await call_tool(
        "change_invoice_status",
        {"invoice_id": 1, "status": "paid"},
        elicitation_callback=elicitation_cb(confirm=False),
    )

    assert result.isError


async def test_no_elicitation_first_call_demands_two_phase_confirm() -> None:
    result = await call_tool("delete_client", {"client_id": 5})

    assert result.isError
    text = result_text(result)
    assert "CONFIRMATION REQUIRED" in text
    assert "confirm=true" in text  # steers the model to the two-phase fallback


async def test_no_elicitation_confirm_true_executes() -> None:
    result = await call_tool("delete_client", {"client_id": 5, "confirm": True})

    assert not result.isError
    assert result.structuredContent == {"deleted_client_id": 5}


async def test_confirm_true_does_not_bypass_elicitation_dialog() -> None:
    result = await call_tool(
        "change_invoice_status",
        {"invoice_id": 1, "status": "paid", "confirm": True},
        elicitation_callback=elicitation_cb(action="decline"),
    )

    assert result.isError  # dialog-capable client: the dialog decision wins


async def test_skip_env_bypasses_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(config.ENV_SKIP_CONFIRM, "1")

    result = await call_tool("delete_client", {"client_id": 5})

    assert not result.isError
    assert result.structuredContent == {"deleted_client_id": 5}


async def test_update_approval_summary_contains_values() -> None:
    captured: list[str] = []

    async def capturing_cb(context, params):  # noqa: ANN001, ANN202
        from mcp.types import ElicitResult

        captured.append(params.message)
        return ElicitResult(action="accept", content={"confirm": True})

    result = await call_tool(
        "update_client",
        {"client_id": 5, "fields": {"email": "new@acme.pl"}},
        elicitation_callback=capturing_cb,
    )

    assert not result.isError
    assert "email='new@acme.pl'" in captured[0]


async def test_change_invoice_status_rejects_unknown_status_via_schema() -> None:
    result = await call_tool(
        "change_invoice_status",
        {"invoice_id": 1, "status": "destroyed"},
        elicitation_callback=APPROVE,
    )

    assert result.isError  # rejected by the Literal enum in the tool schema


async def test_per_page_above_100_rejected_by_schema() -> None:
    result = await call_tool("list_invoices", {"per_page": 500})

    assert result.isError


async def test_bad_date_format_rejected_by_schema() -> None:
    result = await call_tool("list_invoices", {"date_from": "27-07-2026"})

    assert result.isError


async def test_empty_update_fields_rejected_by_schema() -> None:
    result = await call_tool(
        "update_invoice",
        {"invoice_id": 1, "fields": {}},
        elicitation_callback=APPROVE,
    )

    assert result.isError


async def test_write_roundtrip_all_tools_approved() -> None:
    cases = [
        ("update_invoice", {"invoice_id": 1, "fields": {"buyer_email": "n@acme.pl"}}),
        ("change_invoice_status", {"invoice_id": 1, "status": "paid"}),
        (
            "change_cost_invoice_approval_status",
            {"invoice_id": 1, "approval_status": "accepted"},
        ),
        ("create_client", {"name": "ACME Sp. z o.o."}),
        ("update_client", {"client_id": 5, "fields": {"email": "n@acme.pl"}}),
        ("delete_client", {"client_id": 5}),
        ("create_product", {"name": "Abonament", "price_net": "89.0"}),
        (
            "update_product",
            {"product_id": 9, "fields": {"price_net": "99.0", "price_gross": "121.77"}},
        ),
        ("create_payment", {"price": 500.0, "invoice_id": 1}),
        ("delete_payment", {"payment_id": 77}),
        ("send_invoice_by_email", {"invoice_id": 1, "email_to": ["client@acme.pl"]}),
    ]
    for name, args in cases:
        result = await call_tool(name, args, elicitation_callback=APPROVE)
        assert not result.isError, f"{name} failed: {result.content}"


# -- steering errors ------------------------------------------------------------


async def test_not_found_error_steers_to_list_tools() -> None:
    result = await call_tool("get_invoice", {"invoice_id": 999})

    assert result.isError
    text = result_text(result)
    assert "list_" in text  # points the agent at list_* for valid ids


# -- config --------------------------------------------------------------------


def test_missing_env_vars_raise_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    config.set_client(None)
    for name in (
        "FAKTUROWNIA_DOMAIN",
        "FAKTUROWNIA_API_TOKEN",
        "INVOICEOCEAN_DOMAIN",
        "INVOICEOCEAN_API_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ConfigError, match="FAKTUROWNIA_DOMAIN"):
        config._build_client()


def test_invoiceocean_env_aliases_work(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("FAKTUROWNIA_DOMAIN", "FAKTUROWNIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("INVOICEOCEAN_DOMAIN", "mycompany.invoiceocean.com")
    monkeypatch.setenv("INVOICEOCEAN_API_TOKEN", "tok")

    client = config._build_client()
    assert client.base_url == "https://mycompany.invoiceocean.com"


def test_fakturownia_env_wins_over_invoiceocean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKTUROWNIA_DOMAIN", "firma")
    monkeypatch.setenv("FAKTUROWNIA_API_TOKEN", "tok")
    monkeypatch.setenv("INVOICEOCEAN_DOMAIN", "other.invoiceocean.com")

    client = config._build_client()
    assert client.base_url == "https://firma.fakturownia.pl"


async def test_skip_confirm_via_invoiceocean_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FAKTUROWNIA_SKIP_CONFIRM", raising=False)
    monkeypatch.setenv("INVOICEOCEAN_SKIP_CONFIRM", "1")

    result = await call_tool("delete_client", {"client_id": 5})

    assert not result.isError
