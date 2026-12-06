"""Notensatz local project ideas."""
from xw_office.services.ideas.stores import NotationIdeasStore
from xw_office.ui.widgets.idea_workspace import IdeaWorkspace


class NotationView(IdeaWorkspace):
    """Independent notation project list and local persistence."""

    store_class = NotationIdeasStore
    module_name = "Notensatz"
    page_title = "Notensatz — Ideen & Projekte"
    entry_title = "Neues Projekt"
    title_placeholder = "Projekt / Etüde"
    channel_label = "Typ"
    channels = ("", "transposition", "digitalisierung", "satz", "review")
    lanes = ("backlog", "in_progress", "done")
    body_placeholder = "Skizzen, Quellen-PDFs, Zieltonarten ..."
    list_title = "Gespeicherte Einträge"
