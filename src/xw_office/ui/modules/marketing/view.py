"""Marketing local idea capture; separate from web Content Studio."""
from xw_office.services.ideas.stores import MarketingIdeasStore
from xw_office.ui.widgets.idea_workspace import IdeaWorkspace


class MarketingView(IdeaWorkspace):
    """Collect marketing ideas locally with existing persistence."""

    store_class = MarketingIdeasStore
    page_title = "Marketing — Ideen & Content-Planung"
