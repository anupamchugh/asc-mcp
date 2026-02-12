#!/usr/bin/env python3
"""
asc-mcp — App Store Connect MCP Server

The WRITE-side MCP for App Store Connect. Every other ASC MCP can list apps.
This one ships them: metadata, screenshots, age rating, pricing, review submission.

Design: single tool with action parameter (Jesse Vincent MCP philosophy).
Auth: JWT ES256 via .p8 key file.

Usage in .mcp.json:
{
  "mcpServers": {
    "asc": {
      "command": "python3",
      "args": ["path/to/asc-mcp/server.py"],
      "env": {
        "ASC_KEY_ID": "YOUR_KEY_ID",
        "ASC_ISSUER_ID": "YOUR_ISSUER_ID",
        "ASC_KEY_PATH": "~/.private_keys/AuthKey_XXXX.p8"
      }
    }
  }
}
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastmcp import FastMCP

mcp = FastMCP(
    "asc-mcp",
    instructions="App Store Connect write-side MCP. Ships apps: metadata, screenshots, age rating, pricing, review submission.",
)

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def _get_config() -> Dict[str, str]:
    key_id = os.environ.get("ASC_KEY_ID", "")
    issuer_id = os.environ.get("ASC_ISSUER_ID", "")
    key_path = os.environ.get("ASC_KEY_PATH", "")
    if key_path:
        key_path = str(Path(key_path).expanduser())
    # Auto-discover from ~/private_keys/ if not set
    if not key_path or not key_id:
        pk_dir = Path.home() / "private_keys"
        if pk_dir.exists():
            keys = list(pk_dir.glob("AuthKey_*.p8"))
            if keys and not key_path:
                key_path = str(keys[0])
            if keys and not key_id:
                key_id = keys[0].stem.replace("AuthKey_", "")
    return {"key_id": key_id, "issuer_id": issuer_id, "key_path": key_path}


def _get_token() -> str:
    try:
        import jwt
    except ImportError:
        raise RuntimeError("PyJWT required: pip install PyJWT cryptography")

    cfg = _get_config()
    if not all([cfg["key_id"], cfg["issuer_id"], cfg["key_path"]]):
        missing = [k for k, v in cfg.items() if not v]
        raise RuntimeError(f"Missing ASC config: {missing}. Set ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY_PATH env vars.")

    with open(cfg["key_path"], "r") as f:
        key = f.read()

    payload = {
        "iss": cfg["issuer_id"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 1200,
        "aud": "appstoreconnect-v1",
    }
    return jwt.encode(payload, key, algorithm="ES256", headers={"kid": cfg["key_id"]})


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _api(method: str, path: str, data: Optional[Dict] = None) -> Dict[str, Any]:
    """Make an ASC API request. Returns parsed JSON or error dict."""
    token = _get_token()
    url = f"https://api.appstoreconnect.apple.com{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        resp = urllib.request.urlopen(req)
        if resp.status == 204:
            return {"ok": True}
        return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        err_body = e.read().decode()[:2000]
        try:
            err_json = json.loads(err_body)
            errors = err_json.get("errors", [])
            messages = [f"{e.get('detail', e.get('title', 'Unknown'))}" for e in errors]
            return {"ok": False, "status": e.code, "errors": messages}
        except Exception:
            return {"ok": False, "status": e.code, "raw": err_body}


def _upload_binary(url: str, data: bytes, headers: Dict[str, str], method: str = "PUT") -> bool:
    """Upload binary data to a pre-signed URL."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        urllib.request.urlopen(req)
        return True
    except Exception as e:
        return False


# ---------------------------------------------------------------------------
# Schema constants (the stuff that burns tokens if you don't know them)
# ---------------------------------------------------------------------------

# Age rating: every field, correct types. This took 6 API round-trips to discover.
AGE_RATING_FIELDS_ENUM = {
    "alcoholTobaccoOrDrugUseOrReferences",
    "contests",
    "gamblingSimulated",
    "horrorOrFearThemes",
    "matureOrSuggestiveThemes",
    "medicalOrTreatmentInformation",
    "profanityOrCrudeHumor",
    "sexualContentGraphicAndNudity",
    "sexualContentOrNudity",
    "violenceCartoonOrFantasy",
    "violenceRealistic",
    "violenceRealisticProlongedGraphicOrSadistic",
    "gunsOrOtherWeapons",
}
AGE_RATING_FIELDS_BOOL = {
    "gambling",
    "unrestrictedWebAccess",
    "userGeneratedContent",
    "ageAssurance",
    "messagingAndChat",
    "lootBox",
    "parentalControls",
    "advertising",
    "healthOrWellnessTopics",
}
AGE_RATING_ENUM_VALUES = {"NONE", "INFREQUENT_OR_MILD", "FREQUENT_OR_INTENSE"}

# Screenshot display types
SCREENSHOT_TYPES = {
    "iphone_67": "APP_IPHONE_67",     # 1290x2796 iPhone 15 Pro Max
    "iphone_65": "APP_IPHONE_65",     # 1284x2778 iPhone 11 Pro Max
    "iphone_61": "APP_IPHONE_61",     # 1179x2556 iPhone 15 Pro
    "iphone_55": "APP_IPHONE_55",     # 1242x2208 iPhone 8 Plus
    "ipad_pro_6g_129": "APP_IPAD_PRO_3GEN_129",
    "ipad_pro_6g_11": "APP_IPAD_PRO_3GEN_11",
}

# Category IDs (use these strings, NOT UUIDs)
CATEGORIES = {
    "books": "BOOKS", "business": "BUSINESS", "developer_tools": "DEVELOPER_TOOLS",
    "education": "EDUCATION", "entertainment": "ENTERTAINMENT", "finance": "FINANCE",
    "food_and_drink": "FOOD_AND_DRINK", "games": "GAMES", "graphics_and_design": "GRAPHICS_AND_DESIGN",
    "health_and_fitness": "HEALTH_AND_FITNESS", "lifestyle": "LIFESTYLE", "medical": "MEDICAL",
    "music": "MUSIC", "navigation": "NAVIGATION", "news": "NEWS", "photo_and_video": "PHOTO_AND_VIDEO",
    "productivity": "PRODUCTIVITY", "reference": "REFERENCE", "shopping": "SHOPPING",
    "social_networking": "SOCIAL_NETWORKING", "sports": "SPORTS", "travel": "TRAVEL",
    "utilities": "UTILITIES", "weather": "WEATHER",
}


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------

def _action_list_apps() -> str:
    result = _api("GET", "/v1/apps?limit=50")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    apps = []
    for app in result.get("data", []):
        a = app["attributes"]
        apps.append({
            "id": app["id"],
            "name": a.get("name"),
            "bundleId": a.get("bundleId"),
            "sku": a.get("sku"),
        })
    return json.dumps({"ok": True, "apps": apps})


def _action_get_app(app_id: str) -> str:
    result = _api("GET", f"/v1/apps/{app_id}")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    a = result["data"]["attributes"]
    # Get versions
    versions = _api("GET", f"/v1/apps/{app_id}/appStoreVersions")
    ver_list = []
    for v in versions.get("data", []):
        va = v["attributes"]
        ver_list.append({
            "id": v["id"],
            "version": va.get("versionString"),
            "state": va.get("appStoreState"),
            "copyright": va.get("copyright"),
        })
    return json.dumps({
        "ok": True,
        "app": {"id": app_id, "name": a.get("name"), "bundleId": a.get("bundleId")},
        "versions": ver_list,
    })


def _action_find_app(bundle_id: str) -> str:
    result = _api("GET", f"/v1/apps?filter[bundleId]={bundle_id}")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    apps = result.get("data", [])
    if not apps:
        return json.dumps({"ok": False, "error": f"No app found with bundleId: {bundle_id}"})
    app = apps[0]
    a = app["attributes"]
    return json.dumps({
        "ok": True,
        "id": app["id"],
        "name": a.get("name"),
        "bundleId": a.get("bundleId"),
    })


def _action_get_version(version_id: str) -> str:
    result = _api("GET", f"/v1/appStoreVersions/{version_id}")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    a = result["data"]["attributes"]
    # Get localization
    locs = _api("GET", f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations")
    loc_list = []
    for loc in locs.get("data", []):
        la = loc["attributes"]
        loc_list.append({
            "id": loc["id"],
            "locale": la.get("locale"),
            "description": (la.get("description") or "")[:100] + "...",
            "keywords": la.get("keywords"),
            "promotionalText": la.get("promotionalText"),
            "supportUrl": la.get("supportUrl"),
        })
    return json.dumps({
        "ok": True,
        "version": a.get("versionString"),
        "state": a.get("appStoreState"),
        "copyright": a.get("copyright"),
        "localizations": loc_list,
    })


def _action_get_builds(app_id: str) -> str:
    result = _api("GET", f"/v1/builds?filter[app]={app_id}&sort=-uploadedDate&limit=5")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    builds = []
    for b in result.get("data", []):
        a = b["attributes"]
        builds.append({
            "id": b["id"],
            "version": a.get("version"),
            "state": a.get("processingState"),
            "uploaded": a.get("uploadedDate"),
            "encryption": a.get("usesNonExemptEncryption"),
        })
    return json.dumps({"ok": True, "builds": builds})


def _action_upload_metadata(
    version_id: str,
    description: Optional[str] = None,
    keywords: Optional[str] = None,
    promotional_text: Optional[str] = None,
    support_url: Optional[str] = None,
    marketing_url: Optional[str] = None,
    whats_new: Optional[str] = None,
) -> str:
    # Get the en-US localization ID
    locs = _api("GET", f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations")
    if "ok" in locs and not locs["ok"]:
        return json.dumps(locs)

    loc = None
    for l in locs.get("data", []):
        if l["attributes"]["locale"] == "en-US":
            loc = l
            break
    if not loc:
        return json.dumps({"ok": False, "error": "No en-US localization found"})

    attrs = {}
    if description is not None:
        attrs["description"] = description
    if keywords is not None:
        attrs["keywords"] = keywords
    if promotional_text is not None:
        attrs["promotionalText"] = promotional_text
    if support_url is not None:
        attrs["supportUrl"] = support_url
    if marketing_url is not None:
        attrs["marketingUrl"] = marketing_url
    if whats_new is not None:
        attrs["whatsNew"] = whats_new

    if not attrs:
        return json.dumps({"ok": False, "error": "No metadata fields provided"})

    result = _api("PATCH", f"/v1/appStoreVersionLocalizations/{loc['id']}", {
        "data": {
            "type": "appStoreVersionLocalizations",
            "id": loc["id"],
            "attributes": attrs,
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "updated": list(attrs.keys())})


def _action_upload_app_info(
    app_id: str,
    subtitle: Optional[str] = None,
    privacy_url: Optional[str] = None,
    primary_category: Optional[str] = None,
    secondary_category: Optional[str] = None,
) -> str:
    # Get app info
    infos = _api("GET", f"/v1/apps/{app_id}/appInfos")
    if "ok" in infos and not infos["ok"]:
        return json.dumps(infos)

    info = infos["data"][0]
    info_id = info["id"]
    results = []

    # Update localization (subtitle, privacy URL)
    if subtitle is not None or privacy_url is not None:
        locs = _api("GET", f"/v1/appInfos/{info_id}/appInfoLocalizations")
        loc = None
        for l in locs.get("data", []):
            if l["attributes"]["locale"] == "en-US":
                loc = l
                break
        if loc:
            attrs = {}
            if subtitle is not None:
                attrs["subtitle"] = subtitle
            if privacy_url is not None:
                attrs["privacyPolicyUrl"] = privacy_url
            result = _api("PATCH", f"/v1/appInfoLocalizations/{loc['id']}", {
                "data": {
                    "type": "appInfoLocalizations",
                    "id": loc["id"],
                    "attributes": attrs,
                }
            })
            results.append({"localization": "ok" if "ok" not in result or result.get("data") else result})

    # Update categories
    if primary_category or secondary_category:
        relationships = {}
        if primary_category:
            cat_id = CATEGORIES.get(primary_category.lower(), primary_category.upper())
            relationships["primaryCategory"] = {"data": {"type": "appCategories", "id": cat_id}}
        if secondary_category:
            cat_id = CATEGORIES.get(secondary_category.lower(), secondary_category.upper())
            relationships["secondaryCategory"] = {"data": {"type": "appCategories", "id": cat_id}}

        result = _api("PATCH", f"/v1/appInfos/{info_id}", {
            "data": {"type": "appInfos", "id": info_id, "relationships": relationships}
        })
        results.append({"categories": "ok" if "ok" not in result or result.get("data") else result})

    return json.dumps({"ok": True, "results": results})


def _action_set_age_rating(app_id: str, all_none: bool = True, overrides: Optional[Dict] = None) -> str:
    """Set age rating. If all_none=True, sets everything to NONE/False (4+ rating).
    Override specific fields with the overrides dict."""
    infos = _api("GET", f"/v1/apps/{app_id}/appInfos")
    if "ok" in infos and not infos["ok"]:
        return json.dumps(infos)

    age_id = infos["data"][0]["id"]

    # Build the full attributes — ALL fields required in one call
    attrs = {}
    for field in AGE_RATING_FIELDS_ENUM:
        attrs[field] = "NONE"
    for field in AGE_RATING_FIELDS_BOOL:
        attrs[field] = False

    # Apply overrides
    if overrides:
        for k, v in overrides.items():
            if k in AGE_RATING_FIELDS_ENUM:
                if v not in AGE_RATING_ENUM_VALUES:
                    return json.dumps({"ok": False, "error": f"Invalid value '{v}' for {k}. Use: {AGE_RATING_ENUM_VALUES}"})
                attrs[k] = v
            elif k in AGE_RATING_FIELDS_BOOL:
                attrs[k] = bool(v)
            else:
                return json.dumps({"ok": False, "error": f"Unknown age rating field: {k}. Valid enum fields: {AGE_RATING_FIELDS_ENUM}. Valid bool fields: {AGE_RATING_FIELDS_BOOL}"})

    result = _api("PATCH", f"/v1/ageRatingDeclarations/{age_id}", {
        "data": {"type": "ageRatingDeclarations", "id": age_id, "attributes": attrs}
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "rating": "4+" if all_none and not overrides else "custom"})


def _action_set_copyright(version_id: str, copyright_text: str) -> str:
    result = _api("PATCH", f"/v1/appStoreVersions/{version_id}", {
        "data": {
            "type": "appStoreVersions",
            "id": version_id,
            "attributes": {"copyright": copyright_text},
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "copyright": copyright_text})


def _action_set_content_rights(app_id: str, uses_third_party: bool = False) -> str:
    value = "USES_THIRD_PARTY_CONTENT" if uses_third_party else "DOES_NOT_USE_THIRD_PARTY_CONTENT"
    result = _api("PATCH", f"/v1/apps/{app_id}", {
        "data": {"type": "apps", "id": app_id, "attributes": {"contentRightsDeclaration": value}}
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "contentRights": value})


def _action_set_encryption(build_id: str, uses_non_exempt: bool = False) -> str:
    result = _api("PATCH", f"/v1/builds/{build_id}", {
        "data": {
            "type": "builds",
            "id": build_id,
            "attributes": {"usesNonExemptEncryption": uses_non_exempt},
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "usesNonExemptEncryption": uses_non_exempt})


def _action_set_pricing_free(app_id: str) -> str:
    # Get the free price point for USA
    points = _api("GET", f"/v1/apps/{app_id}/appPricePoints?filter[territory]=USA&limit=1")
    if "ok" in points and not points["ok"]:
        return json.dumps(points)

    free_point = points["data"][0]["id"] if points.get("data") else None
    if not free_point:
        return json.dumps({"ok": False, "error": "Could not find free price point"})

    result = _api("POST", "/v1/appPriceSchedules", {
        "data": {
            "type": "appPriceSchedules",
            "relationships": {
                "app": {"data": {"type": "apps", "id": app_id}},
                "baseTerritory": {"data": {"type": "territories", "id": "USA"}},
                "manualPrices": {"data": [{"type": "appPrices", "id": "${price1}"}]},
            },
        },
        "included": [{
            "type": "appPrices",
            "id": "${price1}",
            "attributes": {"startDate": None},
            "relationships": {
                "appPricePoint": {"data": {"type": "appPricePoints", "id": free_point}},
            },
        }],
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "pricing": "FREE"})


def _action_attach_build(version_id: str, build_id: str) -> str:
    result = _api("PATCH", f"/v1/appStoreVersions/{version_id}", {
        "data": {
            "type": "appStoreVersions",
            "id": version_id,
            "relationships": {
                "build": {"data": {"type": "builds", "id": build_id}},
            },
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "attached": build_id})


def _action_create_review_detail(
    version_id: str,
    first_name: str,
    last_name: str,
    phone: str,
    email: str,
    notes: Optional[str] = None,
    demo_required: bool = False,
) -> str:
    attrs = {
        "contactFirstName": first_name,
        "contactLastName": last_name,
        "contactPhone": phone,
        "contactEmail": email,
        "demoAccountRequired": demo_required,
    }
    if notes:
        attrs["notes"] = notes

    result = _api("POST", "/v1/appStoreReviewDetails", {
        "data": {
            "type": "appStoreReviewDetails",
            "attributes": attrs,
            "relationships": {
                "appStoreVersion": {"data": {"type": "appStoreVersions", "id": version_id}},
            },
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "reviewDetail": result["data"]["id"]})


def _action_upload_screenshots(
    version_id: str,
    display_type: str,
    screenshot_paths: List[str],
) -> str:
    # Resolve display type
    dtype = SCREENSHOT_TYPES.get(display_type.lower(), display_type.upper())

    # Get localization
    locs = _api("GET", f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations")
    loc = None
    for l in locs.get("data", []):
        if l["attributes"]["locale"] == "en-US":
            loc = l
            break
    if not loc:
        return json.dumps({"ok": False, "error": "No en-US localization"})

    loc_id = loc["id"]

    # Check for existing set of this type and delete it
    sets = _api("GET", f"/v1/appStoreVersionLocalizations/{loc_id}/appScreenshotSets")
    for s in sets.get("data", []):
        if s["attributes"]["screenshotDisplayType"] == dtype:
            # Delete existing screenshots first
            existing = _api("GET", f"/v1/appScreenshotSets/{s['id']}/appScreenshots")
            for ss in existing.get("data", []):
                _api("DELETE", f"/v1/appScreenshots/{ss['id']}")
            _api("DELETE", f"/v1/appScreenshotSets/{s['id']}")

    # Create new set
    new_set = _api("POST", "/v1/appScreenshotSets", {
        "data": {
            "type": "appScreenshotSets",
            "attributes": {"screenshotDisplayType": dtype},
            "relationships": {
                "appStoreVersionLocalization": {
                    "data": {"type": "appStoreVersionLocalizations", "id": loc_id}
                }
            },
        }
    })
    if "ok" in new_set and not new_set["ok"]:
        return json.dumps(new_set)

    set_id = new_set["data"]["id"]
    uploaded = []

    for filepath in screenshot_paths:
        path = Path(filepath).expanduser()
        if not path.exists():
            uploaded.append({"file": str(path), "ok": False, "error": "File not found"})
            continue

        file_data = path.read_bytes()
        filesize = len(file_data)
        checksum = hashlib.md5(file_data).hexdigest()

        # Reserve
        reservation = _api("POST", "/v1/appScreenshots", {
            "data": {
                "type": "appScreenshots",
                "attributes": {"fileName": path.name, "fileSize": filesize},
                "relationships": {
                    "appScreenshotSet": {"data": {"type": "appScreenshotSets", "id": set_id}},
                },
            }
        })
        if "ok" in reservation and not reservation["ok"]:
            uploaded.append({"file": path.name, "ok": False, "errors": reservation.get("errors")})
            continue

        ss_id = reservation["data"]["id"]
        ops = reservation["data"]["attributes"]["uploadOperations"]

        # Upload chunks
        success = True
        for op in ops:
            headers = {h["name"]: h["value"] for h in op["requestHeaders"]}
            chunk = file_data[op["offset"]:op["offset"] + op["length"]]
            if not _upload_binary(op["url"], chunk, headers, op["method"]):
                success = False
                break

        if not success:
            uploaded.append({"file": path.name, "ok": False, "error": "Upload failed"})
            continue

        # Commit
        commit = _api("PATCH", f"/v1/appScreenshots/{ss_id}", {
            "data": {
                "type": "appScreenshots",
                "id": ss_id,
                "attributes": {"uploaded": True, "sourceFileChecksum": checksum},
            }
        })
        state = commit.get("data", {}).get("attributes", {}).get("assetDeliveryState", {}).get("state", "UNKNOWN")
        uploaded.append({"file": path.name, "ok": True, "state": state})

    return json.dumps({"ok": True, "set_id": set_id, "type": dtype, "screenshots": uploaded})


def _action_submit_for_review(app_id: str, version_id: str) -> str:
    # Create review submission
    submission = _api("POST", "/v1/reviewSubmissions", {
        "data": {
            "type": "reviewSubmissions",
            "relationships": {
                "app": {"data": {"type": "apps", "id": app_id}},
            },
        }
    })
    if "ok" in submission and not submission["ok"]:
        return json.dumps(submission)

    sub_id = submission["data"]["id"]

    # Add version item
    item = _api("POST", "/v1/reviewSubmissionItems", {
        "data": {
            "type": "reviewSubmissionItems",
            "relationships": {
                "reviewSubmission": {"data": {"type": "reviewSubmissions", "id": sub_id}},
                "appStoreVersion": {"data": {"type": "appStoreVersions", "id": version_id}},
            },
        }
    })
    if "ok" in item and not item["ok"]:
        return json.dumps({"ok": False, "step": "add_version", "errors": item.get("errors")})

    # Confirm submission
    confirm = _api("PATCH", f"/v1/reviewSubmissions/{sub_id}", {
        "data": {
            "type": "reviewSubmissions",
            "id": sub_id,
            "attributes": {"submitted": True},
        }
    })
    if "ok" in confirm and not confirm["ok"]:
        return json.dumps({"ok": False, "step": "confirm", "errors": confirm.get("errors")})

    state = confirm.get("data", {}).get("attributes", {}).get("state", "UNKNOWN")
    return json.dumps({"ok": True, "submission_id": sub_id, "state": state})


def _action_check_submission(app_id: str) -> str:
    result = _api("GET", f"/v1/apps/{app_id}/reviewSubmissions?sort=-submittedDate&limit=3")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    subs = []
    for s in result.get("data", []):
        subs.append({
            "id": s["id"],
            "state": s["attributes"].get("state"),
            "submittedDate": s["attributes"].get("submittedDate"),
        })
    return json.dumps({"ok": True, "submissions": subs})


def _action_schema() -> str:
    """Return all known schemas — saves the agent from discovering them via trial and error."""
    return json.dumps({
        "ok": True,
        "age_rating": {
            "enum_fields (use NONE/INFREQUENT_OR_MILD/FREQUENT_OR_INTENSE)": sorted(AGE_RATING_FIELDS_ENUM),
            "bool_fields (use true/false)": sorted(AGE_RATING_FIELDS_BOOL),
        },
        "screenshot_types": SCREENSHOT_TYPES,
        "categories": CATEGORIES,
        "notes": [
            "Age rating: ALL fields required in a single PATCH call",
            "Categories use string IDs like 'TRAVEL', not UUIDs",
            "Review detail phone must be international format: '+44 844 209 0611'",
            "Privacy nutrition labels cannot be set via API — use ASC web UI",
            "Encryption: most apps use usesNonExemptEncryption=false (HTTPS only)",
        ],
    })


# ---------------------------------------------------------------------------
# Main tool
# ---------------------------------------------------------------------------

@mcp.tool()
def asc(
    action: str,
    app_id: Optional[str] = None,
    bundle_id: Optional[str] = None,
    version_id: Optional[str] = None,
    build_id: Optional[str] = None,
    # Metadata
    description: Optional[str] = None,
    keywords: Optional[str] = None,
    promotional_text: Optional[str] = None,
    support_url: Optional[str] = None,
    privacy_url: Optional[str] = None,
    marketing_url: Optional[str] = None,
    whats_new: Optional[str] = None,
    subtitle: Optional[str] = None,
    copyright_text: Optional[str] = None,
    # Categories
    primary_category: Optional[str] = None,
    secondary_category: Optional[str] = None,
    # Age rating
    all_none: bool = True,
    overrides: Optional[str] = None,
    # Content rights
    uses_third_party: bool = False,
    # Encryption
    uses_non_exempt: bool = False,
    # Review detail
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    notes: Optional[str] = None,
    demo_required: bool = False,
    # Screenshots
    display_type: Optional[str] = None,
    screenshot_paths: Optional[List[str]] = None,
) -> str:
    """
    App Store Connect — the WRITE side. Ships apps from CLI.

    Actions:
      READ:
        schema         — Return all ASC API schemas (age rating fields, categories, screenshot types)
        list_apps      — List all apps
        find_app       — Find app by bundle_id
        get_app        — Get app details + versions (needs app_id)
        get_version    — Get version details + localizations (needs version_id)
        get_builds     — List recent builds (needs app_id)
        check_submission — Check review submission status (needs app_id)

      WRITE:
        upload_metadata     — Upload description/keywords/promo/etc (needs version_id + fields)
        upload_app_info     — Set subtitle/privacy_url/categories (needs app_id + fields)
        set_age_rating      — Set age rating, all NONE by default (needs app_id)
        set_copyright       — Set copyright text (needs version_id + copyright_text)
        set_content_rights  — Declare content rights (needs app_id)
        set_encryption      — Set encryption compliance (needs build_id)
        set_pricing_free    — Set price to FREE (needs app_id)
        attach_build        — Attach build to version (needs version_id + build_id)
        create_review_detail — Set reviewer contact info (needs version_id + contact fields)
        upload_screenshots  — Upload screenshots (needs version_id + display_type + screenshot_paths)
        submit_for_review   — Submit for App Review (needs app_id + version_id)

    Returns JSON with ok=true/false.
    """
    action = action.lower().strip()

    try:
        if action == "schema":
            return _action_schema()
        elif action == "list_apps":
            return _action_list_apps()
        elif action == "find_app":
            if not bundle_id:
                return json.dumps({"ok": False, "error": "bundle_id required"})
            return _action_find_app(bundle_id)
        elif action == "get_app":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_get_app(app_id)
        elif action == "get_version":
            if not version_id:
                return json.dumps({"ok": False, "error": "version_id required"})
            return _action_get_version(version_id)
        elif action == "get_builds":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_get_builds(app_id)
        elif action == "check_submission":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_check_submission(app_id)
        elif action == "upload_metadata":
            if not version_id:
                return json.dumps({"ok": False, "error": "version_id required"})
            return _action_upload_metadata(version_id, description, keywords, promotional_text, support_url, marketing_url, whats_new)
        elif action == "upload_app_info":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_upload_app_info(app_id, subtitle, privacy_url, primary_category, secondary_category)
        elif action == "set_age_rating":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            overrides_dict = json.loads(overrides) if overrides else None
            return _action_set_age_rating(app_id, all_none, overrides_dict)
        elif action == "set_copyright":
            if not version_id or not copyright_text:
                return json.dumps({"ok": False, "error": "version_id and copyright_text required"})
            return _action_set_copyright(version_id, copyright_text)
        elif action == "set_content_rights":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_set_content_rights(app_id, uses_third_party)
        elif action == "set_encryption":
            if not build_id:
                return json.dumps({"ok": False, "error": "build_id required"})
            return _action_set_encryption(build_id, uses_non_exempt)
        elif action == "set_pricing_free":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_set_pricing_free(app_id)
        elif action == "attach_build":
            if not version_id or not build_id:
                return json.dumps({"ok": False, "error": "version_id and build_id required"})
            return _action_attach_build(version_id, build_id)
        elif action == "create_review_detail":
            if not version_id:
                return json.dumps({"ok": False, "error": "version_id required"})
            if not all([first_name, last_name, phone, email]):
                return json.dumps({"ok": False, "error": "first_name, last_name, phone (international format like +44 844 209 0611), email required"})
            return _action_create_review_detail(version_id, first_name, last_name, phone, email, notes, demo_required)
        elif action == "upload_screenshots":
            if not version_id or not display_type or not screenshot_paths:
                return json.dumps({
                    "ok": False,
                    "error": "version_id, display_type, screenshot_paths required",
                    "valid_types": SCREENSHOT_TYPES,
                })
            return _action_upload_screenshots(version_id, display_type, screenshot_paths)
        elif action == "submit_for_review":
            if not app_id or not version_id:
                return json.dumps({"ok": False, "error": "app_id and version_id required"})
            return _action_submit_for_review(app_id, version_id)
        else:
            return json.dumps({
                "ok": False,
                "error": f"Unknown action: {action}",
                "actions": "schema | list_apps | find_app | get_app | get_version | get_builds | check_submission | upload_metadata | upload_app_info | set_age_rating | set_copyright | set_content_rights | set_encryption | set_pricing_free | attach_build | create_review_detail | upload_screenshots | submit_for_review",
            })
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e)})


if __name__ == "__main__":
    mcp.run()
