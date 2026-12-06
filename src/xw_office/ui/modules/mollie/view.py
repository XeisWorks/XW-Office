"""Mollie authorized queue desktop view."""
from xw_office.ui.widgets.daily_queue import DailyQueueView


class MollieView(DailyQueueView):
    """Read-only Mollie authorized queue, opened from invoices."""

    queue_key = "mollie"
    queue_title = "Mollie Authorized"
    detail_title = "Zahlung"
