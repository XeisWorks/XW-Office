"""Unified configuration: YAML defaults + .env secrets."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import yaml
from dotenv import load_dotenv

logger = logging.getLogger(__name__)
_ConfigT = TypeVar("_ConfigT")


@dataclass(frozen=True)
class WindowConfig:
    width: int = 1600
    height: int = 1000
    remember_geometry: bool = True


@dataclass(frozen=True)
class SidebarConfig:
    default_collapsed: bool = False
    width_expanded: int = 220
    width_collapsed: int = 60


@dataclass(frozen=True)
class AppSection:
    name: str = "XeisWorks Office"
    theme: str = "dark_gold"
    language: str = "de"
    window: WindowConfig = field(default_factory=WindowConfig)
    sidebar: SidebarConfig = field(default_factory=SidebarConfig)


@dataclass(frozen=True)
class RateLimitConfig:
    requests_per_second: int = 2
    cooldown_seconds: int = 5


@dataclass(frozen=True)
class SevdeskSection:
    """sevDesk REST settings. HTTP retry applies to idempotent GET calls in clients."""

    base_url: str = "https://my.sevdesk.de/api/v1"
    api_token: str = ""
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)
    cache_ttl_seconds: int = 180
    http_max_retries: int = 3
    http_retry_backoff_seconds: float = 0.75


@dataclass(frozen=True)
class WixSection:
    base_url_v1: str = "https://www.wixapis.com/stores/v1"
    base_url_v3: str = "https://www.wixapis.com/stores/v3"
    api_key: str = ""
    site_id: str = ""
    account_id: str = ""

    @property
    def shipping_tenant(self) -> str:
        return ":".join(filter(None, (self.account_id, self.site_id)))


@dataclass(frozen=True)
class FlowApiSection:
    """Read-only XW-Flow endpoints used for cross-repository analytics."""

    base_url: str = ""
    timeout_seconds: float = 10.0


@dataclass(frozen=True)
class FlowShippingApiSection:
    """XW-Flow bridge used by desktop shipment and print queues."""

    base_url: str = ""
    timeout_seconds: float = 10.0


@dataclass(frozen=True)
class FinanzOnlineSection:
    wsdl_url: str = ""
    operation_name: str = "submitUva"
    session_wsdl_url: str = "https://finanzonline.bmf.gv.at/fonws/ws/sessionService.wsdl"
    upload_wsdl_url: str = "https://finanzonline.bmf.gv.at/fon/ws/fileuploadService.wsdl"
    fastnr: str = ""
    hersteller_id: str = ""
    u30_xsd_path: str = ""
    u13_xsd_path: str = ""
    test_mode: bool = True
    submit_timeout_seconds: int = 30


@dataclass(frozen=True)
class PrintProfile:
    """Named print configuration for a specific printer role."""

    id: str = ""
    label: str = ""
    printer_name: str = ""
    dpi: int | None = None
    placement_mode: str = "paper_origin"
    page_size: str = ""
    orientation: str = ""
    scale_mode: str = "none"
    scale_percent: float = 100.0
    alignment: str = "top_left"
    x_offset_mm: float = 0.0
    y_offset_mm: float = 0.0
    rotate_degrees: int = 0
    normalize_page_size: str = ""
    max_upscale_percent: float = 100.0
    render_color_mode: str = "auto"
    black_enhancement: str = "auto"
    black_threshold: int = 180
    backend: str = "qt_raster"
    native_pdf_exe: str = ""


@dataclass(frozen=True)
class PrintingSection:
    """Print settings. ``configured_printer_names`` = expected Windows printer names on print PC."""

    music_dpi: int = 600
    invoice_dpi: int = 300
    buffer_quantity: int = 3
    rate_limit_seconds: int = 1
    invoice_printer: str = ""
    label_printer: str = ""
    label_model: str = ""
    label_size: str = ""
    label_template_path: str = ""
    configured_printer_names: list[str] = field(default_factory=list)
    # Named profiles loaded from YAML (list[dict] from YAML → list[PrintProfile] via loader)
    print_profiles: list[dict[str, Any]] = field(default_factory=list)

    @staticmethod
    def _profile_from_entry(entry: dict[str, Any]) -> PrintProfile:
        return PrintProfile(
            id=str(entry.get("id") or ""),
            label=str(entry.get("label") or ""),
            printer_name=str(entry.get("printer_name") or ""),
            dpi=int(entry["dpi"]) if entry.get("dpi") else None,
            placement_mode=str(entry.get("placement_mode") or "paper_origin"),
            page_size=str(entry.get("page_size") or ""),
            orientation=str(entry.get("orientation") or ""),
            scale_mode=str(entry.get("scale_mode") or "none"),
            scale_percent=float(entry.get("scale_percent") or 100.0),
            alignment=str(entry.get("alignment") or "top_left"),
            x_offset_mm=float(entry.get("x_offset_mm") or 0.0),
            y_offset_mm=float(entry.get("y_offset_mm") or 0.0),
            rotate_degrees=int(entry.get("rotate_degrees") or 0),
            normalize_page_size=str(entry.get("normalize_page_size") or ""),
            max_upscale_percent=float(entry.get("max_upscale_percent") or 100.0),
            render_color_mode=str(entry.get("render_color_mode") or "auto"),
            black_enhancement=str(entry.get("black_enhancement") or "auto"),
            black_threshold=int(entry.get("black_threshold") or 180),
            backend=str(entry.get("backend") or "qt_raster"),
            native_pdf_exe=str(entry.get("native_pdf_exe") or ""),
        )

    def resolve_profile(self, profile_id: str) -> PrintProfile | None:
        """Return the PrintProfile for *profile_id*, or None if not found."""
        for entry in self.print_profiles:
            if isinstance(entry, dict) and entry.get("id") == profile_id:
                return self._profile_from_entry(entry)
        return None

    def all_profiles(self) -> list[PrintProfile]:
        """Return all configured print profiles as typed objects."""
        result: list[PrintProfile] = []
        for entry in self.print_profiles:
            if isinstance(entry, dict) and entry.get("id"):
                result.append(self._profile_from_entry(entry))
        return result


@dataclass(frozen=True)
class InventorySection:
    alarm_threshold: int = 5
    auto_sync_on_start: bool = True
    start_stock_booking_enabled: bool = False


@dataclass(frozen=True)
class CrmSection:
    fuzzy_match_threshold: int = 75
    duplicate_scan_on_sync: bool = True
    # Legacy merge-loser handling: "delete_if_empty" tries to delete the
    # duplicate and archives it (name-prefixed) if sevDesk refuses because
    # it still has linked documents; "archive_always" never deletes;
    # "ignore" only writes the merged fields to the master and leaves the
    # duplicate untouched.
    merge_loser_policy: str = "delete_if_empty"


@dataclass(frozen=True)
class ClearingSection:
    """Payment-clearing tuning knobs that used to be literals in the legacy script."""

    # SEPA transfers can arrive later than immediate Stripe payments, so
    # historical sevDesk invoices/transactions use a wider matching window.
    sepa_lookback_days: int = 90
    # Accepted 2-digit invoice-year prefixes for direct B2B bank-transfer
    # invoice-number matching (see xw_office.services.clearing.b2b_reference).
    b2b_year_prefixes: list[str] = field(default_factory=lambda: ["24", "25", "26", "27"])


@dataclass(frozen=True)
class B2bCreditSection:
    """Safety gate for unpaid B2B invoices before START can have side effects."""

    enabled: bool = True
    default_net_limit: float = 1000.0
    payment_account_name: str = ""
    prepayment_method_id: int = 0
    prepayment_bank_account_id: int = 0
    prepayment_invoice_approved: bool = False
    reminder_days_before_due: int = 7
    first_due_days: int = 7
    second_send_after_days: int = 14
    second_due_after_days: int = 21
    third_send_after_days: int = 35
    third_due_after_days: int = 42


@dataclass(frozen=True)
class SkuRulesSection:
    print_prefixes: list[str] = field(default_factory=lambda: ["XW-4", "XW-6", "XW-7"])
    unreleased_prefixes: list[str] = field(default_factory=lambda: ["XW-600"])


@dataclass(frozen=True)
class DigitalLicensesSection:
    """Configuration for manually controlled licensed sheet-music delivery."""

    output_dir: str = r"OneDrive - XeisWorks\02 XeisWorks\24 Digitale Lizensierung"
    alarm_label: str = "DIGITALE LIEFERUNG OFFEN"
    approved_legacy_wix_order_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TransfersSection:
    """Offene Überweisungen (transfer@ mailbox alarm). Superseded by the
    XW-Flow "ÜBERWEISUNG:"-Task (which now carries the same QR/PDF/OpenAI
    helpers), so the ALARM button here is disabled by default via
    config/default.yaml — set alarm_enabled back to true to bring it back."""

    alarm_enabled: bool = True


@dataclass(frozen=True)
class CustomerAftercareAiSection:
    enabled: bool = True
    min_confidence_for_prefill: float = 0.75


@dataclass(frozen=True)
class CustomerAftercareB2bSection:
    wait_for_next_order: bool = True
    max_wait_days: int = 20


@dataclass(frozen=True)
class CustomerAftercareCourtesySection:
    default_enabled: bool = True
    product_discount_percent: int = 30
    shipping_discount_percent: int = 100


@dataclass(frozen=True)
class CustomerAftercarePollingSection:
    inbox_seconds: int = 300
    due_check_seconds: int = 60
    wix_order_check_seconds: int = 60


@dataclass(frozen=True)
class CustomerAftercareSection:
    """Tuning knobs for the Lieferkorrekturen ("customer aftercare") workflow."""

    enabled: bool = True
    ai: CustomerAftercareAiSection = field(default_factory=CustomerAftercareAiSection)
    b2b: CustomerAftercareB2bSection = field(default_factory=CustomerAftercareB2bSection)
    courtesy: CustomerAftercareCourtesySection = field(
        default_factory=CustomerAftercareCourtesySection
    )
    polling: CustomerAftercarePollingSection = field(
        default_factory=CustomerAftercarePollingSection
    )


@dataclass(frozen=True)
class ProductHubSection:
    """XW Product Hub migration feature flags (docs/product_hub/, build-plan §4).

    Kept off by default until each corresponding PR explicitly turns a flag on for its
    scope; ``inventory_master_enabled`` in particular must stay false until the PR15
    cutover preconditions are verified (see docs/product_hub/XW_PRODUCT_HUB_CODEX_5_6_LUNA_BUILD_PLAN.md).
    """

    catalog_read_enabled: bool = False
    catalog_write_enabled: bool = False
    sync_push_enabled: bool = False
    inventory_shadow_enabled: bool = False
    inventory_master_enabled: bool = False
    shared_catalog_enabled: bool = False
    desktop_api_url: str = ""
    desktop_api_token: str = ""


@dataclass(frozen=True)
class AppConfig:
    """Immutable application configuration assembled from YAML + env."""
    app: AppSection = field(default_factory=AppSection)
    sevdesk: SevdeskSection = field(default_factory=SevdeskSection)
    wix: WixSection = field(default_factory=WixSection)
    flow_api: FlowApiSection = field(default_factory=FlowApiSection)
    flow_shipping_api: FlowShippingApiSection = field(default_factory=FlowShippingApiSection)
    finanzonline: FinanzOnlineSection = field(default_factory=FinanzOnlineSection)
    printing: PrintingSection = field(default_factory=PrintingSection)
    inventory: InventorySection = field(default_factory=InventorySection)
    crm: CrmSection = field(default_factory=CrmSection)
    clearing: ClearingSection = field(default_factory=ClearingSection)
    b2b_credit: B2bCreditSection = field(default_factory=B2bCreditSection)
    sku_rules: SkuRulesSection = field(default_factory=SkuRulesSection)
    digital_licenses: DigitalLicensesSection = field(default_factory=DigitalLicensesSection)
    transfers: TransfersSection = field(default_factory=TransfersSection)
    customer_aftercare: CustomerAftercareSection = field(default_factory=CustomerAftercareSection)
    product_hub: ProductHubSection = field(default_factory=ProductHubSection)
    database_url: str = ""
    fernet_master_key: str = ""


def _merge_dataclass(cls: type[_ConfigT], data: dict[str, Any]) -> _ConfigT:
    """Recursively build a frozen dataclass from a dict."""
    field_types = {f.name: f.type for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    kwargs: dict[str, Any] = {}
    for key, value in data.items():
        if key not in field_types:
            continue
        ft = field_types[key]
        if isinstance(ft, str):
            ft = eval(ft)  # noqa: S307 — resolve forward refs
        if isinstance(value, dict) and hasattr(ft, "__dataclass_fields__"):
            kwargs[key] = _merge_dataclass(ft, value)
        elif isinstance(value, list):
            kwargs[key] = list(value)
        else:
            kwargs[key] = value
    return cls(**kwargs)


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """Load config from YAML and the active environment, return frozen AppConfig."""
    if not os.getenv("DOPPLER_PROJECT"):
        load_dotenv()

    if config_path is None:
        root = Path(__file__).resolve().parents[3]
        config_path = root / "config" / "default.yaml"

    yaml_data: dict[str, Any] = {}
    config_file = Path(config_path)
    if config_file.exists():
        with open(config_file, encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
        if loaded is None:
            yaml_data = {}
        elif isinstance(loaded, dict) and all(isinstance(key, str) for key in loaded):
            yaml_data = loaded
        else:
            raise ValueError(f"Config file must contain a YAML object at its root: {config_file}")
    else:
        logger.warning("Config file not found: %s — using defaults", config_path)

    yaml_data.setdefault("sevdesk", {})["api_token"] = os.getenv("SEVDESK_API_TOKEN", "")
    yaml_data.setdefault("wix", {})["api_key"] = os.getenv("WIX_API_KEY", "")
    yaml_data.setdefault("wix", {})["site_id"] = os.getenv("WIX_SITE_ID", "")
    yaml_data.setdefault("wix", {})["account_id"] = os.getenv("WIX_ACCOUNT_ID", "")
    if "XW_DIGITAL_LICENSES_OUTPUT_DIR" in os.environ:
        yaml_data.setdefault("digital_licenses", {})["output_dir"] = os.environ[
            "XW_DIGITAL_LICENSES_OUTPUT_DIR"
        ]
    yaml_data.setdefault("flow_api", {})["base_url"] = os.getenv(
        "XW_FLOW_API_BASE_URL",
        yaml_data.setdefault("flow_api", {}).get("base_url", ""),
    )
    yaml_data.setdefault("flow_shipping_api", {})["base_url"] = os.getenv(
        "XW_FLOW_SHIPPING_API_BASE_URL",
        yaml_data.setdefault("flow_shipping_api", {}).get("base_url", ""),
    )
    yaml_data.setdefault("finanzonline", {})["wsdl_url"] = os.getenv(
        "FON_SOAP_WSDL",
        yaml_data.setdefault("finanzonline", {}).get("wsdl_url", ""),
    )
    yaml_data.setdefault("finanzonline", {})["operation_name"] = os.getenv(
        "FON_SOAP_OPERATION",
        yaml_data.setdefault("finanzonline", {}).get("operation_name", "submitUva"),
    )
    yaml_data.setdefault("finanzonline", {})["session_wsdl_url"] = os.getenv(
        "FON_SESSION_WSDL",
        yaml_data.setdefault("finanzonline", {}).get(
            "session_wsdl_url",
            "https://finanzonline.bmf.gv.at/fonws/ws/sessionService.wsdl",
        ),
    )
    yaml_data.setdefault("finanzonline", {})["upload_wsdl_url"] = os.getenv(
        "FON_UPLOAD_WSDL",
        yaml_data.setdefault("finanzonline", {}).get(
            "upload_wsdl_url",
            "https://finanzonline.bmf.gv.at/fon/ws/fileuploadService.wsdl",
        ),
    )
    yaml_data.setdefault("finanzonline", {})["fastnr"] = (
        os.getenv("FINANZONLINE_FASTNR", "")
        or os.getenv("FINANZONLINE_STEUERNUMMER", "")
        or os.getenv("FON_STEUERNUMMER", "")
        or os.getenv("FON_FASTNR", "")
        or yaml_data.setdefault("finanzonline", {}).get("fastnr", "")
    )
    yaml_data.setdefault("finanzonline", {})["hersteller_id"] = (
        os.getenv("FON_HERSTELLER_ID", "")
        or os.getenv("FINANZONLINE_UID", "")
        or yaml_data.setdefault("finanzonline", {}).get("hersteller_id", "")
    )
    yaml_data.setdefault("finanzonline", {})["u30_xsd_path"] = os.getenv(
        "FON_U30_XSD",
        yaml_data.setdefault("finanzonline", {}).get("u30_xsd_path", ""),
    )
    yaml_data.setdefault("finanzonline", {})["u13_xsd_path"] = os.getenv(
        "FON_U13_XSD",
        yaml_data.setdefault("finanzonline", {}).get("u13_xsd_path", ""),
    )
    yaml_data.setdefault("finanzonline", {})["test_mode"] = str(
        os.getenv(
            "FON_SOAP_TEST_MODE",
            str(yaml_data.setdefault("finanzonline", {}).get("test_mode", True)),
        )
    ).strip().lower() in {"1", "true", "yes", "ja", "on"}
    db_url = os.getenv("DATABASE_URL", "").strip()
    db_public_url = os.getenv("DATABASE_PUBLIC_URL", "").strip()
    if db_url and ".railway.internal" in db_url and db_public_url:
        # Local desktop setups cannot resolve Railway internal hostnames.
        yaml_data["database_url"] = db_public_url
    else:
        yaml_data["database_url"] = db_url or db_public_url
    yaml_data["fernet_master_key"] = os.getenv("FERNET_MASTER_KEY", "")
    yaml_data.setdefault("product_hub", {})["desktop_api_url"] = os.getenv(
        "XW_PRODUCT_HUB_DESKTOP_API_URL", ""
    )
    yaml_data.setdefault("product_hub", {})["desktop_api_token"] = os.getenv(
        "XW_PRODUCT_HUB_DESKTOP_API_TOKEN", "")
    hub_read_flag = os.getenv("XW_PRODUCT_HUB_CATALOG_READ_ENABLED", "").strip()
    if hub_read_flag:
        yaml_data.setdefault("product_hub", {})["catalog_read_enabled"] = (
            hub_read_flag.lower() in {"1", "true", "yes", "ja", "on"}
        )
    for env_name, config_name in (
        ("XW_PRODUCT_HUB_CATALOG_WRITE_ENABLED", "catalog_write_enabled"),
        ("XW_PRODUCT_HUB_SYNC_PUSH_ENABLED", "sync_push_enabled"),
        ("XW_PRODUCT_HUB_INVENTORY_SHADOW_ENABLED", "inventory_shadow_enabled"),
        ("XW_PRODUCT_HUB_INVENTORY_MASTER_ENABLED", "inventory_master_enabled"),
        ("XW_PRODUCT_HUB_SHARED_CATALOG_ENABLED", "shared_catalog_enabled"),
    ):
        flag = os.getenv(env_name, "").strip()
        if flag:
            yaml_data.setdefault("product_hub", {})[config_name] = flag.lower() in {
                "1", "true", "yes", "ja", "on"
            }

    return _merge_dataclass(AppConfig, yaml_data)
