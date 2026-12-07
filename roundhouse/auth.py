"""Role-based access (NFR-08) and the engineering-authority boundary (K5, NFR-04).

PROTOTYPE LIMITATION: identity is taken from the X-User / X-Role request
headers. That is a stand-in so the *permission model* can be tested. A real
deployment must put this behind real authentication (SSO or similar) and HTTPS.
"""
from __future__ import annotations

from .errors import Forbidden

ROLES = ("Volunteer", "Curator", "Engineer", "Viewer", "Admin")


class Actor:
    def __init__(self, name: str, role: str):
        self.name = name
        self.role = role

    def __repr__(self):
        return f"Actor({self.name!r}, {self.role!r})"


# action -> roles allowed
PERMISSIONS: dict[str, set[str]] = {
    "intake":            {"Volunteer", "Curator", "Admin"},
    "extract":           {"Curator", "Admin"},
    "review":            {"Curator"},
    "escalate":          {"Curator"},
    "engineer_decide":   {"Engineer"},          # the ONLY path to engineering status
    "relation_review":   {"Curator"},
    "wanted_update":     {"Curator", "Admin"},
    "search":            set(ROLES),
    "ask":               set(ROLES),
    "search_candidates": {"Curator", "Engineer", "Admin"},
    "view_image":        {"Volunteer", "Curator", "Engineer", "Admin", "Viewer"},
    "package_create":    {"Curator"},
    "package_release":   {"Curator"},
    "package_read":      {"Curator", "Engineer", "Admin", "Viewer"},
    "export":            {"Curator", "Admin"},
    "audit_read":        {"Curator", "Admin"},
    "fixity":            {"Admin"},
    "loco_add":          set(ROLES),          # anyone may CONTRIBUTE; a contribution is a candidate until a Curator verifies it
    "loco_queue":        {"Curator", "Engineer", "Admin"},
    "loco_review":       {"Curator"},
    "loco_view":         set(ROLES),
    "loco_view_sensitive": {"Curator", "Engineer", "Admin"},
    "queue":             {"Curator", "Engineer", "Admin"},
}


def require(actor: Actor, action: str) -> None:
    allowed = PERMISSIONS.get(action)
    if allowed is None:
        raise Forbidden(f"unknown action {action!r}")
    if actor.role not in allowed:
        raise Forbidden(f"role {actor.role!r} may not perform {action!r}")
