# //// Neoffice — added file (no upstream equivalent): the curated mini-boot the embedded
# //// Frappe chrome runs on (711dfb1, 7e7e34c, 16eec35, 46cc218, 19d0c21, 2dae000, f3cec27).
# //// /mint renders the native sidebar and navbar WITHOUT desk.bundle.js, so nothing fills
# //// frappe.boot; this builds a small, stable subset instead of the ~150 KB session payload
# //// whose shape moves with the installed apps. Read by mint/www/mint.py.
"""Mini-boot for the Frappe Desk shell (sidebar + navbar) embedded in /mint.

Frappe Desk bundles (billing.bundle.js, nora_debug.js, etc.) expect certain
keys on `frappe.boot` at `$(document).ready` time. Since we do NOT load those
bundles in our website page (pattern copied from Builder/CRM/LMS + the
neoconstruction integration), we instead inject a curated subset of the
bootinfo just large enough for the navbar/sidebar to render correctly and for
defensive reads to never hit `undefined`.

The full `frappe.sessions.get()` payload is ~150 KB and can change shape
between Frappe versions; this curated view is ~10-20 KB and exposes a stable
contract the React components depend on.
"""
from __future__ import annotations

import frappe


# Curated boot keys consumed by FrappeNavbar / FrappeSidebar React components.
# Anything not listed here is dropped from `frappe.boot` to keep the payload
# small and the contract stable. Add new keys here whenever the UI needs them.
NAVBAR_BOOT_KEYS = (
    "user",
    "user_info",
    "navbar_settings",
    "desk_settings",
    "sysdefaults",
    "sitename",
    "lang",
    "letter_heads",
    "app_data",
    "apps_data",
    "surface_apps",
    "neoffice_wiki_url",
    "allowed_workspaces",
    "home_page",
    "notification_settings",
    "energy_points_enabled",
    "points",
    "app_logo_url",
    "changelog_feed",
    "time_zone",
    "timezone_info",
    "is_fc_site",
    "developer_mode",
    "lang_dict",
    # Sidebar-specific keys (consumed by FrappeSidebar React component).
    # `sidebar_pages` carries the workspace tree (parent_page, public flag,
    # icon, indicator_color, sequence_id, is_hidden, ...).
    "sidebar_pages",
    "workspace_to_app_map",
    "module_app",
    # NoraLearn integration relies on these keys when the popup is mounted.
    "neoffice_settings",
    # `docs` carries the metadocs (DocType/Role/User/etc.) preloaded by Frappe.
    # main.tsx calls `frappe.model.sync(frappe.boot.docs)` so this MUST be set
    # — otherwise React never mounts (Object.sync throws on undefined.docs).
    "docs",
    # The cockpit reads the same keys as in Drive or LMS (neoffice_theme.cockpit_boot.COCKPIT_BOOT_KEYS): remote
    # assistance, Simple mode and its spaces, and the workspaces only advanced mode has. Without them /mint drew
    # advanced mode's row of icons in Simple mode, where the desk shows the logo and NORA only (2026-10-05).
    "neo_assist",
    "neo_mode",
    "neo_simple_spaces",
    "neoffice_advanced_only_workspaces",
)


def _load_ui_translations() -> dict:
    """Load translations for the apps whose strings the embedded Frappe shell
    uses (sidebar + navbar labels). Without `desk.bundle.js`, Frappe never
    pushes these strings into `frappe._messages` — we have to bake them in
    the mini-boot ourselves, otherwise `__("Help")` etc. always return EN.
    """
    from frappe.translate import get_all_translations

    try:
        # `get_all_translations(lang)` returns the merged dict for ALL apps
        # in the user's language. It's cached internally by Frappe, so the
        # cost is paid once per worker.
        return get_all_translations(frappe.local.lang) or {}
    except Exception:
        return {}


# //// Neoffice — added (semantic collisions). The SPA reads ONE flat dictionary: every installed app's French,
# //// merged in load order, so a bare English key is won by whichever app loads last. mint's bank sense of
# //// `Transfer` (« Virement »: money moving between two bank accounts) lost it to the generic « Transférer »
# //// that ERPNext's asset/share transfers and our softphone need. The SPA is a committed build and cannot
# //// pass a translation context, so the dictionary handed to it carries mint's sense under the bare key,
# //// looked up through its context. A language without the context entry keeps its bare word (Frappe's
# //// own fallback), so nothing changes for it.
# //// `Bank Entry` is the same case the other way round (27.12.2026): on the bank screen it is the button that books a
# //// journal entry (« Écriture de journal »), and that word, under the bare key, renamed the type « Bank Entry » of
# //// every Journal Entry of the ERP: its list of types offered « Écriture de journal » twice.
def _keep_bank_senses(messages: dict) -> None:
    """Put mint's own sense of a bare key back into the dictionary handed to the SPA.

    One explicit `_()` call per sense: `bench generate-pot-file` then extracts the context and
    `update-po-files` keeps its French.
    """
    from frappe import _

    for text, word in (
        ("Transfer", _("Transfer", context="Bank transfer")),
        ("Bank Entry", _("Bank Entry", context="Bank reconciliation")),
    ):
        messages[text] = word


# //// Neoffice — added function (see get_navbar_boot).
def _theme_chrome_keys(bootinfo) -> dict:
    """neoffice_theme's chrome keys (neo_*, neocockpit_*, neoffice_*) for a desk user, who reads them all on /app."""
    if frappe.get_cached_value("User", frappe.session.user, "user_type") != "System User":
        return {}
    try:
        from neoffice_theme.cockpit_boot import theme_boot_keys
    except ImportError:
        return {}
    return theme_boot_keys(bootinfo)


def _apply_neoffice_theme_filters(bootinfo) -> None:
    """Run the `extend_bootinfo` hooks the desk runs, so this page gets what /app/home gets.

    frappe.sessions.get() fires them for the desk; get_bootinfo() does not. They give the same
    app_data, workspaces and form width as /app/home, and the keys the cockpit reads in every other
    app (neoffice_theme.cockpit_boot.get_cockpit_boot runs them the same way): Simple mode and its
    spaces, remote assistance. A hand-picked list of the theme's filters lagged behind its hooks,
    and Simple mode never reached this page (2026-10-05).

    Fail open per hook: one broken hook must not break the SPA boot.
    """
    for hook in frappe.get_hooks("extend_bootinfo"):
        try:
            frappe.get_attr(hook)(bootinfo=bootinfo)
        except Exception:
            continue

    _translate_sidebar_labels(bootinfo)


def _translate_sidebar_labels(bootinfo) -> None:
    """Translate sidebar_pages/app_data titles server-side via frappe._().

    Defensive layer: even though Mint ships a full __messages dict and the
    React shell calls __() on render, applying server-side translation here
    keeps the data shape identical to /app/home and protects against any
    React render path that forgets to wrap a label in __(). Uses the
    existing FR/DE/IT .po entries — zero new strings.
    """
    from frappe import _

    def _xlate(s):
        return _(s) if isinstance(s, str) and s else s

    sp = getattr(bootinfo, "sidebar_pages", None)
    if isinstance(sp, dict):
        pages = sp.get("pages") or []
    elif isinstance(sp, list):
        pages = sp
    else:
        pages = []
    for p in pages:
        if isinstance(p, dict) and p.get("title"):
            p["title"] = _xlate(p["title"])

    for app in getattr(bootinfo, "app_data", None) or []:
        if isinstance(app, dict):
            if app.get("app_title"):
                app["app_title"] = _xlate(app["app_title"])
            if app.get("title"):
                app["title"] = _xlate(app["title"])


def get_navbar_boot() -> dict:
    """Return the curated bootinfo subset used by FrappeNavbar/FrappeSidebar.

    Always sets `is_fc_site` and `developer_mode` (even if missing upstream)
    so that downstream JS bundles never see `undefined` on a defensive read.

    Bakes the UI translations directly into `__messages` so the embedded
    shell's `__()` calls resolve in the user's language without needing
    desk.bundle.js.

    Re-applies neoffice_theme's `extend_bootinfo` filters explicitly so
    `app_data`, `workspaces` and form-width preferences match /app/home.
    """
    from frappe.boot import get_bootinfo

    full = get_bootinfo()

    # Apply neoffice_theme's app/workspace filters explicitly so /mint
    # matches /app/home (extend_bootinfo runs in get_bootinfo() but does not
    # always reach the website-page payload — see boot_override.py).
    _apply_neoffice_theme_filters(full)

    boot = {k: full.get(k) for k in NAVBAR_BOOT_KEYS}
    # //// Neoffice — and every key neoffice_theme sets for its chrome, whatever its name. The list above lagged
    # //// twice behind the theme: Simple mode on 05.10, the two-level menu on 07.10, when /mint drew the old
    # //// one-level menu while the desk listed the spaces. An account without a desk gets nothing more than before.
    boot.update(_theme_chrome_keys(full))
    boot.setdefault("is_fc_site", False)
    boot.setdefault("developer_mode", bool(frappe.conf.get("developer_mode")))
    # Merge boot's stock `__messages` (country names, etc.) with the full
    # translation dict of every installed app so the embedded shell can
    # translate any UI string it ships.
    messages = dict(full.get("__messages") or {})
    messages.update(_load_ui_translations())
    # //// Neoffice — added: see _keep_bank_senses().
    _keep_bank_senses(messages)
    boot["__messages"] = messages
    return boot


# //// Neoffice — added function (no upstream equivalent).
def get_framed_boot() -> dict:
    """The boot of a page framed in a tab of the desk (« /mint?embed=1 »): who it is for, and Mint's own senses.

    The page of a Mint tab built the desk's whole boot again (frappe's get_bootinfo, some 200 queries) and
    carried the dictionary of every installed app (87,000 entries, 8 MB): built, sent and read at each opening of
    a tab, about a second before Mint could start (19.11.2026). The desk around the frame already holds both, for
    the same person: the page takes them from it (mint.html), and asks get_navbar_boot_api only when no desk of
    that person and language is around it. Framed, Mint draws no menu, so the curated chrome keys are not needed.
    """
    messages = {}
    _keep_bank_senses(messages)
    return {
        "take_desk_boot": 1,
        "user": {"name": frappe.session.user},
        "lang": frappe.local.lang,
        "__messages": messages,
    }


# //// Neoffice — added function (no upstream equivalent).
def enforce_desk_user(*, redirect_on_guest: bool = True) -> None:
    """Mint is a screen of the desk: only an account of the desk opens it or reads its boot.

    /mint and its boot answered anyone: a visitor not signed in got the system defaults, the metadata
    and the whole dictionary (8.8 MB, about a second of server per request), and a customer of the
    portal the same boot for their account (neoffice-maintenance#3148). A visitor not signed in goes to
    the login page and comes back (the page), or is refused (a method); a signed-in account without the
    desk is refused. Same rule as the other apps of the desk (CRM, Construction's enforce_access).
    """
    from urllib.parse import quote

    from frappe import _

    user = frappe.session.user
    if user == "Guest":
        if redirect_on_guest:
            request = getattr(frappe.local, "request", None)
            target = request.full_path.rstrip("?") if request else "/mint"
            frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(target)
            redirect = frappe.Redirect()
            redirect.http_status_code = 302
            raise redirect
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    if frappe.get_cached_value("User", user, "user_type") != "System User":
        frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def get_navbar_boot_api() -> dict:
    """HTTP endpoint to refresh navbar boot from the SPA (post settings change)."""
    # //// Neoffice — the desk's accounts only (enforce_desk_user).
    enforce_desk_user(redirect_on_guest=False)
    return get_navbar_boot()
