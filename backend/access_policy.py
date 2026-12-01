"""What each account may do (least privilege): everything is closed unless the account's policy, or an extra given by the admin, opens it.

This is the app's own access control. It has nothing to do with a cloud provider's IAM. The rules are data plus small pure functions, so they
can be read and tested without a database; main.py checks them on every request (hiding a button in the page protects nothing).

* A POLICY is a fixed set of permissions. New accounts have the policy "none" until the admin chooses another one.
* An EXTRA is one more permission that the admin can add to a policy: upload and export are closed in every policy.
* An unknown policy or extra (a typo, a manual database change) gives nothing.
"""
import json
from typing import Iterable, List, Optional, Tuple

PERMISSIONS = {
    "ner.run":          "Find entities (NER)",
    "translate.run":    "Translate text",
    "annotations.view": "See own annotations",
    "annotations.save": "Save own annotations",
    "annotations.edit": "Edit, review and delete own annotations",
    "documents.upload": "Upload documents",
    "export.use":       "Export own annotations",
}

# Named in the policies now, so that the policies do not change meaning later, but nothing uses them yet. They cannot be given as extras:
# a permission given today must not silently open a feature that is built tomorrow.
PLANNED = {
    "shared.view":    "See files and annotations shared by the admin (coming later)",
    "tasks.work":     "Work on assigned tasks (coming later)",
    "files.download": "Download shared files (coming later)",
}

NO_ACCESS = "none"
POLICIES = {
    NO_ACCESS:   ("No access (waiting for approval)", ()),
    "viewer":    ("Viewer", ("shared.view",)),
    "ner":       ("NER only", ("ner.run", "annotations.view", "annotations.save")),
    "translate": ("Translate only", ("translate.run", "annotations.view", "annotations.save")),
    "annotator": ("Annotator", ("ner.run", "translate.run", "annotations.view", "annotations.save", "annotations.edit", "tasks.work")),
}
EXTRAS = ("documents.upload", "export.use")

# Accounts that existed before policies keep what they could already do, until the admin reviews them.
EXISTING_ACCOUNT_POLICY = "annotator"
EXISTING_ACCOUNT_EXTRAS = EXTRAS


def parse_extras(stored: Optional[str]) -> Tuple[str, ...]:
    """The extras stored as a JSON list. Anything unreadable or unknown is ignored (it gives nothing)."""
    try:
        values = json.loads(stored or "[]")
    except (ValueError, TypeError):
        return ()
    if not isinstance(values, list):
        return ()
    return tuple(x for x in EXTRAS if x in values)


def dump_extras(extras: Iterable[str]) -> str:
    chosen = set(extras)
    return json.dumps([x for x in EXTRAS if x in chosen])


def label(policy: Optional[str]) -> str:
    return POLICIES.get(policy or NO_ACCESS, POLICIES[NO_ACCESS])[0]


def accepts_extras(policy: Optional[str]) -> bool:
    """Upload and export only make sense for an account that has annotations of its own."""
    return "annotations.view" in POLICIES.get(policy or NO_ACCESS, ("", ()))[1]


def runs_analyses(policy: Optional[str]) -> bool:
    allowed = POLICIES.get(policy or NO_ACCESS, ("", ()))[1]
    return "ner.run" in allowed or "translate.run" in allowed


def permissions_for(policy: Optional[str], extras: Iterable[str] = ()) -> frozenset:
    """Everything the policy and its extras allow. An unknown policy allows nothing, with or without extras."""
    allowed = set(POLICIES.get(policy or NO_ACCESS, ("", ()))[1])
    if accepts_extras(policy):
        allowed.update(x for x in extras if x in EXTRAS)
    return frozenset(allowed)


def all_permissions() -> frozenset:
    """For the one admin."""
    return frozenset(PERMISSIONS) | frozenset(PLANNED)


def validate(policy: str, extras: Iterable[str]) -> List[str]:
    """Check an admin's choice. Returns the extras without duplicates, in a fixed order; raises ValueError with a message for the admin."""
    if policy not in POLICIES:
        raise ValueError(f"Unknown access policy. Choose one of: {', '.join(POLICIES)}.")
    chosen = set(extras)
    unknown = sorted(str(x) for x in chosen if x not in EXTRAS)
    if unknown:
        raise ValueError(f"These cannot be added as extra permissions: {', '.join(unknown)}.")
    if chosen and not accepts_extras(policy):
        raise ValueError(f"The policy '{label(policy)}' cannot have extra permissions.")
    return [x for x in EXTRAS if x in chosen]


def catalog() -> dict:
    """For the admin screen: the policies, what each one allows, and the extras."""
    names = {**PERMISSIONS, **PLANNED}
    return {
        "policies": [{"key": key, "label": text, "accepts_extras": accepts_extras(key), "needs_analysis_limit": runs_analyses(key),
                      "permissions": [{"key": p, "label": names[p]} for p in allowed]} for key, (text, allowed) in POLICIES.items()],
        "extras": [{"key": x, "label": names[x]} for x in EXTRAS],
    }
