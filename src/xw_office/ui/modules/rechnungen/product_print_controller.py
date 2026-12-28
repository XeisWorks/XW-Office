"""Business orchestration for a single invoice product print."""
from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from xw_office.services.draft_invoice.service import DraftInvoiceService, ProductIssueDecision, ProductPreflightPlan
from xw_office.services.inventory import InventoryService
from xw_office.services.invoice_processing.operation_claims import OperationClaim
from xw_office.services.products.print_decision import (
    MISSING_PART_AFTER_PRINT, MissingPrintArticle, PieceBlock, PrintDecisionEngine, ProductPrintLinkageError,
)
from xw_office.services.printing.planned_pdf_printer import PrintPlanPartialFailure

logger = logging.getLogger(__name__)


class ProductPdfPreparationError(RuntimeError):
    """A product PDF failed validation before a printer job was submitted."""


@dataclass(frozen=True)
class IndividualPrintRequest:
    piece: PieceBlock
    quantity: int
    invoice_ref: str
    print_job: Callable[[], None]


@dataclass(frozen=True)
class ProductPrintBatchResult:
    printed: tuple[str, ...]
    warnings: tuple[str, ...]
    claim_warnings: tuple[str, ...]
    confirmed: int


@dataclass
class ProductPrintBatch:
    remaining: deque[IndividualPrintRequest]
    requested: int
    printed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    claim_warnings: list[str] = field(default_factory=list)
    confirmed: int = 0
    pending: ProductPreflightPlan | None = None

    @classmethod
    def from_jobs(
        cls,
        jobs: list[tuple[PieceBlock, int, Callable[[], None]]],
        invoice_ref: str = "",
        *,
        skipped: list[str] | None = None,
    ) -> ProductPrintBatch:
        batch = cls(
            deque(IndividualPrintRequest(piece, qty, invoice_ref, job) for piece, qty, job in jobs),
            sum(qty for _, qty, _ in jobs),
        )
        if skipped:
            batch.warnings.append("Druckkonfiguration fehlt: " + ", ".join(skipped))
        return batch

    def skip_current(self) -> None:
        request = self.remaining.popleft()
        self.warnings.append(f"{request.piece.sku}: Druck übersprungen.")

    def record_failure(self, sku: str, exc: Exception) -> None:
        logger.warning("Batch product print failed for %s: %s", sku, exc)
        self.warnings.append(self._failure_message(sku, exc))

    @staticmethod
    def _failure_message(sku: str, exc: Exception) -> str:
        if isinstance(exc, ProductPdfPreparationError):
            return f"{sku}: PDF konnte vor dem Druck nicht vorbereitet werden: {exc}"
        if isinstance(exc, ProductPrintLinkageError):
            return str(exc)
        if isinstance(exc, PrintPlanPartialFailure) and exc.completed_copies <= 0:
            return f"{sku}: Keine Kopie wurde gedruckt: {exc}"
        return f"{sku}: Druckergebnis unklar: {exc}"

    def record_result(self, sku: str, result: dict[str, object]) -> None:
        claim_warning = str(result.get("claim_warning") or "").strip()
        if claim_warning:
            self.claim_warnings.append(f"{sku}: {claim_warning}")
            return
        completed = result.get("quantity")
        if isinstance(completed, int) and completed > 0:
            self.confirmed += completed
            suffix = ", ohne Bestandsführung" if result.get("stock_disabled") else ""
            self.printed.append(f"{sku} ({completed}x{suffix})")
        self.warnings.extend(
            f"{sku}: {result[key]}" for key in ("stock_warning", "print_warning") if result.get(key)
        )

    def result(self) -> ProductPrintBatchResult:
        return ProductPrintBatchResult(
            tuple(self.printed), tuple(self.warnings), tuple(self.claim_warnings), self.confirmed
        )


class InvoiceProductPrintController:
    """Coordinate the print claim, physical dispatch and confirmed stock write."""

    def __init__(self, engine: PrintDecisionEngine, inventory: InventoryService) -> None:
        self._engine = engine
        self._inventory = inventory

    def execute_many(
        self,
        jobs: list[tuple[PieceBlock, int, Callable[[], None]]],
        *,
        invoice_ref: str = "",
    ) -> ProductPrintBatchResult:
        batch = ProductPrintBatch.from_jobs(jobs, invoice_ref)
        self.run_batch(batch)
        return batch.result()

    def run_batch(
        self,
        batch: ProductPrintBatch,
        *,
        draft_service: Callable[[], DraftInvoiceService] | None = None,
        creation: tuple[ProductPreflightPlan, ProductIssueDecision] | None = None,
    ) -> None:
        """Pause on the missing article and resume at that request only."""
        while batch.remaining:
            request = batch.remaining[0]
            try:
                result = self.execute_individual(request, draft_service=draft_service, creation=creation)
            except Exception as exc:
                batch.record_failure(request.piece.sku, exc)
            else:
                if isinstance(result, ProductPreflightPlan):
                    batch.pending = result
                    return
                batch.record_result(request.piece.sku, result)
            batch.remaining.popleft()
            creation = None

    def execute_individual(
        self,
        request: IndividualPrintRequest,
        *,
        draft_service: Callable[[], DraftInvoiceService] | None = None,
        creation: tuple[ProductPreflightPlan, ProductIssueDecision] | None = None,
    ) -> dict[str, object] | ProductPreflightPlan:
        """Return a dialog plan only before dispatch, and only on the first attempt."""
        piece = request.piece
        if creation is not None and draft_service is not None:
            plan, decision = creation
            part = draft_service().create_part_from_decision(plan.issues[0], decision, verify_unique=True)
            self._engine.link_print_article(piece, part)
        try:
            return self._execute_request(request)
        except MissingPrintArticle:
            if creation is not None or draft_service is None:
                raise
            return draft_service().build_manual_wix_product_plan(
                sku=piece.sku,
                wix_name=piece.name,
                wix_description=piece.note,
                wix_product_id=piece.product.wix_product_id if piece.product else "",
            )

    def execute(
        self,
        piece: PieceBlock,
        quantity: int,
        *,
        invoice_ref: str,
        print_job: Callable[[], None],
    ) -> dict[str, object]:
        return self._execute_request(IndividualPrintRequest(piece, quantity, invoice_ref, print_job))

    def _execute_request(self, request: IndividualPrintRequest) -> dict[str, object]:
        piece = request.piece
        if isinstance(self._inventory, InventoryService):
            self._inventory.require_print_mode()
        claim = self._engine.acquire_product_print_claim(piece)
        if not claim.acquired:
            logger.warning(
                "Product print blocked: sku=%s claim=%s state=%s error=%s",
                piece.sku, claim.operation_id, claim.state, claim.error,
            )
            return {
                "sku": piece.sku,
                "quantity": 0,
                "blocked_claim": claim,
                "claim_warning": (
                    f"Druck ist durch einen {claim.state}-Claim gesperrt. "
                    "Bei unklarem Druckergebnis erst den physischen Lauf abgleichen. "
                    f"{claim.error}"
                ),
            }

        completed = request.quantity
        print_warning = ""
        try:
            request.print_job()
        except PrintPlanPartialFailure as exc:
            # Preserve confirmed full sets when a later plan target fails.
            completed = exc.completed_copies
            print_warning = str(exc)
            if completed <= 0:
                self._engine.finish_product_print_claim(
                    claim, "failed", error="Kein Exemplar wurde gedruckt"
                )
                raise
        except ProductPdfPreparationError as exc:
            self._engine.finish_product_print_claim(claim, "failed", error=str(exc))
            raise
        except Exception as exc:
            self._engine.finish_product_print_claim(claim, "unknown", error=str(exc))
            raise

        return self._book_confirmed_print(request, completed, claim, print_warning)

    def _book_confirmed_print(
        self,
        request: IndividualPrintRequest,
        completed: int,
        claim: OperationClaim,
        print_warning: str,
    ) -> dict[str, object]:
        piece = request.piece
        part_id = piece.product.sevdesk_part_id if piece.product else ""
        if not str(part_id or "").strip() and not getattr(self._inventory, "master_enabled", False):
            self._engine.finish_product_print_claim(
                claim, "unknown", error=MISSING_PART_AFTER_PRINT
            )
            return {
                "sku": piece.sku,
                "quantity": completed,
                "stock_warning": "kein sevDesk-Part fuer Bestandsbuchung hinterlegt",
                "print_warning": print_warning,
            }

        try:
            new_stock = self._engine.record_confirmed_print(
                piece,
                completed,
                self._inventory,
                operation_id=claim.operation_id,
                invoice_ref=request.invoice_ref,
            )
        except Exception as exc:
            self._engine.finish_product_print_claim(claim, "unknown", error=str(exc))
            logger.warning("Stock update after product print failed: %s", exc)
            return {
                "sku": piece.sku,
                "quantity": completed,
                "stock_warning": str(exc),
                "print_warning": print_warning,
            }

        self._engine.finish_product_print_claim(claim, "succeeded")
        return {
            "sku": piece.sku,
            "quantity": completed,
            "stock_warning": "",
            "local_warning": "",
            "stock_disabled": new_stock is None,
            "print_warning": print_warning,
        }
