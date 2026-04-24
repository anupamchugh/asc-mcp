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
    instructions="App Store Connect MCP. Full pipeline: register bundle ID, ship apps (metadata, screenshots, age rating, pricing, review submission), TestFlight (groups, testers, builds). Use 'schema' for API gotchas. Use 'ship_app' or 'testflight_setup' for one-call composites.",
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
    result = _api("GET", f"/v1/builds?filter[app]={app_id}&sort=-uploadedDate&limit=5&fields[builds]=version,processingState,uploadedDate,usesNonExemptEncryption,minOsVersion,expirationDate")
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
            "minOs": a.get("minOsVersion"),
            "expires": a.get("expirationDate"),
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


# ---------------------------------------------------------------------------
# Bundle ID + TestFlight actions (added from real shipping session gaps)
# ---------------------------------------------------------------------------

def _action_register_bundle_id(identifier: str, name: str, platform: str = "IOS") -> str:
    """Register a new bundle ID. Platform: IOS, MAC_OS, or UNIVERSAL."""
    platform = platform.upper()
    if platform not in ("IOS", "MAC_OS", "UNIVERSAL"):
        return json.dumps({"ok": False, "error": f"Invalid platform: {platform}. Use IOS, MAC_OS, or UNIVERSAL"})

    result = _api("POST", "/v1/bundleIds", {
        "data": {
            "type": "bundleIds",
            "attributes": {
                "identifier": identifier,
                "name": name,
                "platform": platform,
            }
        }
    })
    if "ok" in result and not result["ok"]:
        # 409 = already exists
        if result.get("status") == 409:
            return json.dumps({"ok": True, "already_exists": True, "identifier": identifier})
        return json.dumps(result)
    return json.dumps({
        "ok": True,
        "id": result["data"]["id"],
        "identifier": result["data"]["attributes"]["identifier"],
        "platform": result["data"]["attributes"]["platform"],
    })


def _action_list_beta_groups(app_id: str) -> str:
    """List all beta groups (internal + external) for an app."""
    result = _api("GET", f"/v1/apps/{app_id}/betaGroups?limit=50")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    groups = []
    for g in result.get("data", []):
        a = g["attributes"]
        groups.append({
            "id": g["id"],
            "name": a.get("name"),
            "isInternal": a.get("isInternalGroup"),
            "publicLink": a.get("publicLinkEnabled"),
        })
    return json.dumps({"ok": True, "groups": groups})


def _action_create_beta_group(app_id: str, name: str, is_internal: bool = True) -> str:
    """Create a new beta testing group."""
    result = _api("POST", "/v1/betaGroups", {
        "data": {
            "type": "betaGroups",
            "attributes": {
                "name": name,
                "isInternalGroup": is_internal,
            },
            "relationships": {
                "app": {"data": {"type": "apps", "id": app_id}},
            },
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "group_id": result["data"]["id"], "name": name, "isInternal": is_internal})


def _action_add_build_to_group(group_id: str, build_id: str) -> str:
    """Add a build to a beta testing group."""
    result = _api("POST", f"/v1/betaGroups/{group_id}/relationships/builds", {
        "data": [{"type": "builds", "id": build_id}]
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "group_id": group_id, "build_id": build_id})


def _action_add_beta_tester(
    app_id: str,
    email_addr: str,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    group_id: Optional[str] = None,
) -> str:
    """Add a beta tester by email. Optionally add to a specific group."""
    attrs: Dict[str, Any] = {"email": email_addr}
    if first_name:
        attrs["firstName"] = first_name
    if last_name:
        attrs["lastName"] = last_name

    relationships: Dict[str, Any] = {
        "apps": {"data": [{"type": "apps", "id": app_id}]},
    }
    if group_id:
        relationships["betaGroups"] = {"data": [{"type": "betaGroups", "id": group_id}]}

    result = _api("POST", "/v1/betaTesters", {
        "data": {
            "type": "betaTesters",
            "attributes": attrs,
            "relationships": relationships,
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "tester_id": result["data"]["id"], "email": email_addr})


def _action_list_beta_testers(app_id: str) -> str:
    """List beta testers for an app."""
    result = _api("GET", f"/v1/betaTesters?filter[apps]={app_id}&limit=50")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    testers = []
    for t in result.get("data", []):
        a = t["attributes"]
        testers.append({
            "id": t["id"],
            "email": a.get("email"),
            "firstName": a.get("firstName"),
            "lastName": a.get("lastName"),
            "inviteType": a.get("inviteType"),
            "state": a.get("state"),
        })
    return json.dumps({"ok": True, "testers": testers})


def _action_set_beta_whats_new(build_id: str, whats_new: str) -> str:
    """Set 'What to Test' for a build in TestFlight."""
    # Check for existing localization
    locs = _api("GET", f"/v1/builds/{build_id}/betaBuildLocalizations")
    if "ok" in locs and not locs["ok"]:
        return json.dumps(locs)

    existing = locs.get("data", [])
    if existing:
        loc_id = existing[0]["id"]
        result = _api("PATCH", f"/v1/betaBuildLocalizations/{loc_id}", {
            "data": {
                "type": "betaBuildLocalizations",
                "id": loc_id,
                "attributes": {"whatsNew": whats_new},
            }
        })
    else:
        result = _api("POST", "/v1/betaBuildLocalizations", {
            "data": {
                "type": "betaBuildLocalizations",
                "attributes": {"locale": "en-US", "whatsNew": whats_new},
                "relationships": {
                    "build": {"data": {"type": "builds", "id": build_id}},
                },
            }
        })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "build_id": build_id, "whatsNew": whats_new[:100] + "..."})


def _action_set_beta_app_info(
    app_id: str,
    beta_description: Optional[str] = None,
    feedback_email: Optional[str] = None,
) -> str:
    """Set TestFlight app-level info (description + feedback email)."""
    locs = _api("GET", f"/v1/apps/{app_id}/betaAppLocalizations")
    if "ok" in locs and not locs["ok"]:
        return json.dumps(locs)

    attrs = {}
    if beta_description is not None:
        attrs["description"] = beta_description
    if feedback_email is not None:
        attrs["feedbackEmail"] = feedback_email

    if not attrs:
        return json.dumps({"ok": False, "error": "Provide beta_description and/or feedback_email"})

    existing = locs.get("data", [])
    if existing:
        loc_id = existing[0]["id"]
        result = _api("PATCH", f"/v1/betaAppLocalizations/{loc_id}", {
            "data": {"type": "betaAppLocalizations", "id": loc_id, "attributes": attrs}
        })
    else:
        attrs["locale"] = "en-US"
        result = _api("POST", "/v1/betaAppLocalizations", {
            "data": {
                "type": "betaAppLocalizations",
                "attributes": attrs,
                "relationships": {
                    "app": {"data": {"type": "apps", "id": app_id}},
                },
            }
        })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "updated": list(attrs.keys())})


def _action_testflight_setup(
    app_id: str,
    build_id: str,
    whats_new: str,
    beta_description: Optional[str] = None,
    feedback_email: Optional[str] = None,
    group_name: str = "Internal Testers",
) -> str:
    """Composite: one-call TestFlight setup. Sets encryption, beta info, what-to-test,
    creates/finds internal group, and adds build to it."""
    steps = []

    # 1. Set encryption to false (most apps)
    enc = _action_set_encryption(build_id, uses_non_exempt=False)
    steps.append({"set_encryption": json.loads(enc)})

    # 2. Set beta app info if provided
    if beta_description or feedback_email:
        info = _action_set_beta_app_info(app_id, beta_description, feedback_email)
        steps.append({"beta_app_info": json.loads(info)})

    # 3. Set what to test
    wn = _action_set_beta_whats_new(build_id, whats_new)
    steps.append({"whats_new": json.loads(wn)})

    # 4. Find or create internal group
    groups = _api("GET", f"/v1/apps/{app_id}/betaGroups?filter[isInternalGroup]=true")
    group_id = None
    if groups.get("data"):
        group_id = groups["data"][0]["id"]
        steps.append({"group": "found_existing", "id": group_id, "name": groups["data"][0]["attributes"]["name"]})
    else:
        grp = _api("POST", "/v1/betaGroups", {
            "data": {
                "type": "betaGroups",
                "attributes": {"name": group_name, "isInternalGroup": True},
                "relationships": {"app": {"data": {"type": "apps", "id": app_id}}},
            }
        })
        if grp.get("data"):
            group_id = grp["data"]["id"]
            steps.append({"group": "created", "id": group_id, "name": group_name})
        else:
            steps.append({"group": "failed", "error": grp})

    # 5. Add build to group
    if group_id:
        add = _api("POST", f"/v1/betaGroups/{group_id}/relationships/builds", {
            "data": [{"type": "builds", "id": build_id}]
        })
        steps.append({"add_build_to_group": "ok" if add.get("ok") or add == {"ok": True} else add})

    return json.dumps({"ok": True, "steps": steps})


def _action_ship_app(bundle_id: str) -> str:
    """Composite: prepare an app for submission. Finds the app, latest version,
    latest valid build, sets encryption, attaches build, sets age rating 4+,
    and declares no third-party content."""
    steps = []

    # 1. Find app
    app_result = _api("GET", f"/v1/apps?filter[bundleId]={bundle_id}")
    apps = app_result.get("data", [])
    if not apps:
        return json.dumps({"ok": False, "error": f"App not found: {bundle_id}"})
    app_id = apps[0]["id"]
    app_name = apps[0]["attributes"]["name"]
    steps.append({"app": app_name, "id": app_id})

    # 2. Get latest version
    versions = _api("GET", f"/v1/apps/{app_id}/appStoreVersions?limit=1")
    if not versions.get("data"):
        return json.dumps({"ok": False, "error": "No app store version found"})
    version = versions["data"][0]
    version_id = version["id"]
    version_str = version["attributes"]["versionString"]
    version_state = version["attributes"]["appStoreState"]
    steps.append({"version": version_str, "state": version_state, "id": version_id})

    # 3. Get latest valid build
    builds = _api("GET", f"/v1/builds?filter[app]={app_id}&filter[processingState]=VALID&sort=-uploadedDate&limit=1")
    if not builds.get("data"):
        return json.dumps({"ok": False, "error": "No valid build found. Upload a build first."})
    build = builds["data"][0]
    build_id = build["id"]
    build_ver = build["attributes"]["version"]
    steps.append({"build": build_ver, "id": build_id})

    # 4. Set encryption
    enc = json.loads(_action_set_encryption(build_id, uses_non_exempt=False))
    steps.append({"encryption": enc.get("ok", False)})

    # 5. Attach build to version
    attach = json.loads(_action_attach_build(version_id, build_id))
    steps.append({"attach_build": attach.get("ok", False)})

    # 6. Set age rating 4+
    age = json.loads(_action_set_age_rating(app_id, all_none=True))
    steps.append({"age_rating": age.get("ok", False)})

    # 7. Declare no third-party content
    rights = json.loads(_action_set_content_rights(app_id, uses_third_party=False))
    steps.append({"content_rights": rights.get("ok", False)})

    return json.dumps({
        "ok": True,
        "app_id": app_id,
        "version_id": version_id,
        "build_id": build_id,
        "steps": steps,
        "next": "Now upload_metadata, upload_screenshots, create_review_detail, then submit_for_review",
    })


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
            "TestFlight: use testflight_setup for one-call setup, or individual actions",
            "ship_app: composite that preps an app for submission in one call (find app, attach build, age rating, etc.)",
            "Adding testers: add_beta_tester needs app_id + email, optionally group_id",
            "Diagnostics: get_crash_signatures + get_crash_logs for TestFlight/App Store crash reports",
        ],
    })


# ---------------------------------------------------------------------------
# Diagnostics — crash logs & performance metrics
# ---------------------------------------------------------------------------

def _action_get_crash_signatures(build_id: str) -> str:
    """Get diagnostic (crash) signatures for a build."""
    result = _api(
        "GET",
        f"/v1/builds/{build_id}/diagnosticSignatures"
        f"?filter[diagnosticType]=DISK_WRITES,HANGS,LAUNCHES"
        f"&limit=20",
    )
    if "ok" in result and not result["ok"]:
        # Try without filter (some API versions don't support all types)
        result = _api("GET", f"/v1/builds/{build_id}/diagnosticSignatures?limit=20")
        if "ok" in result and not result["ok"]:
            return json.dumps(result)

    signatures = []
    for sig in result.get("data", []):
        a = sig["attributes"]
        signatures.append({
            "id": sig["id"],
            "type": a.get("diagnosticType"),
            "signature": a.get("signature"),
            "weight": a.get("weight"),
            "insight": a.get("insight"),
        })
    return json.dumps({"ok": True, "build_id": build_id, "signatures": signatures, "count": len(signatures)})


def _action_get_crash_logs(signature_id: str) -> str:
    """Get individual crash log entries for a diagnostic signature."""
    result = _api("GET", f"/v1/diagnosticSignatures/{signature_id}/logs?limit=10")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)

    logs = []
    for log in result.get("data", []):
        a = log["attributes"]
        logs.append({
            "id": log["id"],
            "diagnostic_type": a.get("diagnosticType"),
            "call_stack_tree": a.get("callStackTree"),
        })
    return json.dumps({"ok": True, "signature_id": signature_id, "logs": logs, "count": len(logs)})


def _action_get_perf_metrics(build_id: str) -> str:
    """Get performance and power metrics for a build."""
    result = _api("GET", f"/v1/builds/{build_id}/perfPowerMetrics")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)

    # perfPowerMetrics returns a different structure
    metrics = []
    for item in result.get("data", []):
        metrics.append({
            "id": item.get("id"),
            "type": item.get("type"),
            "attributes": item.get("attributes"),
        })
    return json.dumps({"ok": True, "build_id": build_id, "metrics": metrics, "count": len(metrics)})


def _action_get_beta_feedback(app_id: str) -> str:
    """Get TestFlight beta feedback (includes crash reports submitted by testers)."""
    # First get builds
    builds_result = _api("GET", f"/v1/builds?filter[app]={app_id}&sort=-uploadedDate&limit=5")
    if "ok" in builds_result and not builds_result["ok"]:
        return json.dumps(builds_result)

    all_feedback = []
    for build in builds_result.get("data", []):
        build_id = build["id"]
        build_version = build["attributes"].get("version", "?")
        feedback_result = _api("GET", f"/v1/builds/{build_id}/betaBuildLocalizations")
        if "ok" not in feedback_result or feedback_result.get("ok", True):
            for fb in feedback_result.get("data", []):
                a = fb["attributes"]
                all_feedback.append({
                    "build_id": build_id,
                    "build_version": build_version,
                    "locale": a.get("locale"),
                    "whats_new": a.get("whatsNew"),
                })

        # Also try to get beta tester feedback
        tester_result = _api("GET", f"/v1/builds/{build_id}/individualTesters?limit=10")
        if "ok" not in tester_result or tester_result.get("ok", True):
            for tester in tester_result.get("data", []):
                a = tester["attributes"]
                all_feedback.append({
                    "build_id": build_id,
                    "build_version": build_version,
                    "tester": f"{a.get('firstName', '')} {a.get('lastName', '')}".strip(),
                    "email": a.get("email"),
                    "status": a.get("inviteType"),
                })

    return json.dumps({"ok": True, "feedback": all_feedback, "count": len(all_feedback)})


def _action_diagnose_app(app_id: str) -> str:
    """Composite: get all builds + crash signatures for the most recent builds."""
    builds_result = _api(
        "GET",
        f"/v1/builds?filter[app]={app_id}&sort=-uploadedDate&limit=5"
        f"&fields[builds]=version,processingState,uploadedDate,usesNonExemptEncryption,minOsVersion",
    )
    if "ok" in builds_result and not builds_result["ok"]:
        return json.dumps(builds_result)

    report = {"ok": True, "builds": []}
    for build in builds_result.get("data", []):
        build_id = build["id"]
        attrs = build["attributes"]
        build_info = {
            "id": build_id,
            "version": attrs.get("version"),
            "state": attrs.get("processingState"),
            "uploaded": attrs.get("uploadedDate"),
        }

        # Get crash signatures for this build
        sigs_result = _api("GET", f"/v1/builds/{build_id}/diagnosticSignatures?limit=10")
        if "ok" not in sigs_result or sigs_result.get("ok", True):
            crash_sigs = []
            for sig in sigs_result.get("data", []):
                a = sig["attributes"]
                crash_sigs.append({
                    "id": sig["id"],
                    "type": a.get("diagnosticType"),
                    "signature": a.get("signature"),
                    "weight": a.get("weight"),
                })
            build_info["crash_signatures"] = crash_sigs
            build_info["crash_count"] = len(crash_sigs)
        else:
            build_info["crash_signatures"] = []
            build_info["crash_count"] = 0
            build_info["diag_error"] = sigs_result.get("errors", ["unknown"])

        report["builds"].append(build_info)

    return json.dumps(report)


# ---------------------------------------------------------------------------
# Preflight — submission readiness check
# ---------------------------------------------------------------------------

def _action_preflight(app_id: str) -> str:
    """Check if an app is ready for App Store submission."""
    checks = {}

    # 1. App exists
    app = _api("GET", f"/v1/apps/{app_id}")
    if "ok" in app and not app["ok"]:
        return json.dumps({"ok": False, "error": f"App not found: {app_id}"})
    checks["app"] = {"ok": True, "name": app["data"]["attributes"].get("name")}

    # 2. Version exists and is editable
    versions = _api("GET", f"/v1/apps/{app_id}/appStoreVersions?limit=1")
    if not versions.get("data"):
        checks["version"] = {"ok": False, "error": "No app store version found"}
        return json.dumps({"ok": False, "checks": checks, "blocker": "No version"})

    ver = versions["data"][0]
    version_id = ver["id"]
    state = ver["attributes"].get("appStoreState", "UNKNOWN")
    checks["version"] = {"ok": True, "version": ver["attributes"].get("versionString"), "state": state}

    # 3. Build attached
    build_rel = _api("GET", f"/v1/appStoreVersions/{version_id}/build")
    has_build = bool(build_rel.get("data"))
    checks["build_attached"] = {"ok": has_build}
    if has_build:
        checks["build_attached"]["build_id"] = build_rel["data"]["id"]

    # 4. Metadata (en-US localization with description)
    locs = _api("GET", f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations")
    en_loc = None
    for loc in locs.get("data", []):
        if loc["attributes"]["locale"] == "en-US":
            en_loc = loc
            break
    if en_loc:
        attrs = en_loc["attributes"]
        has_desc = bool(attrs.get("description"))
        has_keywords = bool(attrs.get("keywords"))
        checks["metadata"] = {"ok": has_desc, "description": has_desc, "keywords": has_keywords}
    else:
        checks["metadata"] = {"ok": False, "error": "No en-US localization"}

    # 5. Screenshots
    if en_loc:
        sets = _api("GET", f"/v1/appStoreVersionLocalizations/{en_loc['id']}/appScreenshotSets")
        screenshot_count = 0
        for s in sets.get("data", []):
            shots = _api("GET", f"/v1/appScreenshotSets/{s['id']}/appScreenshots")
            screenshot_count += len(shots.get("data", []))
        checks["screenshots"] = {"ok": screenshot_count > 0, "count": screenshot_count}
    else:
        checks["screenshots"] = {"ok": False, "count": 0}

    # 6. Age rating
    infos = _api("GET", f"/v1/apps/{app_id}/appInfos")
    checks["age_rating"] = {"ok": bool(infos.get("data"))}

    # 7. Review detail
    review = _api("GET", f"/v1/appStoreVersions/{version_id}/appStoreReviewDetail")
    checks["review_detail"] = {"ok": bool(review.get("data"))}

    # Summary
    all_ok = all(c.get("ok", False) for c in checks.values())
    blockers = [name for name, c in checks.items() if not c.get("ok", False)]

    return json.dumps({
        "ok": all_ok,
        "ready_to_submit": all_ok,
        "checks": checks,
        "blockers": blockers if blockers else None,
    })


# ---------------------------------------------------------------------------
# Auto-Renewable Subscription actions
# ---------------------------------------------------------------------------

def _action_list_subscription_groups(app_id: str) -> str:
    result = _api("GET", f"/v1/apps/{app_id}/subscriptionGroups?limit=50")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    groups = []
    for g in result.get("data", []):
        a = g["attributes"]
        groups.append({"id": g["id"], "name": a.get("referenceName")})
    return json.dumps({"ok": True, "groups": groups, "count": len(groups)})


def _action_create_subscription_group(app_id: str, ref_name: str) -> str:
    result = _api("POST", "/v1/subscriptionGroups", {
        "data": {
            "type": "subscriptionGroups",
            "attributes": {"referenceName": ref_name},
            "relationships": {
                "app": {"data": {"type": "apps", "id": app_id}},
            },
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "group_id": result["data"]["id"], "name": ref_name})


def _action_list_subscriptions(group_id: str) -> str:
    result = _api("GET", f"/v1/subscriptionGroups/{group_id}/subscriptions?limit=50")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    subs = []
    for s in result.get("data", []):
        a = s["attributes"]
        subs.append({
            "id": s["id"],
            "name": a.get("name"),
            "productId": a.get("productId"),
            "state": a.get("state"),
            "familySharable": a.get("familySharable"),
            "groupLevel": a.get("groupLevel"),
        })
    return json.dumps({"ok": True, "subscriptions": subs, "count": len(subs)})


def _action_create_subscription(
    group_id: str, product_id: str, ref_name: str,
    group_level: int = 1, family_sharable: bool = False,
    review_note: str = "",
) -> str:
    attrs: Dict[str, Any] = {
        "name": ref_name,
        "productId": product_id,
        "familySharable": family_sharable,
        "groupLevel": group_level,
        "reviewNote": review_note,
    }
    result = _api("POST", "/v1/subscriptions", {
        "data": {
            "type": "subscriptions",
            "attributes": attrs,
            "relationships": {
                "group": {"data": {"type": "subscriptionGroups", "id": group_id}},
            },
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    sub_data = result.get("data", {})
    return json.dumps({
        "ok": True,
        "subscription_id": sub_data.get("id"),
        "productId": sub_data.get("attributes", {}).get("productId"),
        "state": sub_data.get("attributes", {}).get("state"),
    })


def _action_create_subscription_localization(
    subscription_id: str, display_name: str, sub_description: str, locale: str = "en-US",
) -> str:
    result = _api("POST", "/v1/subscriptionLocalizations", {
        "data": {
            "type": "subscriptionLocalizations",
            "attributes": {
                "name": display_name,
                "description": sub_description,
                "locale": locale,
            },
            "relationships": {
                "subscription": {"data": {"type": "subscriptions", "id": subscription_id}},
            },
        }
    })
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "localization_id": result["data"]["id"]})


def _action_create_subscription_full(
    app_id: str, group_name: str, product_id: str, ref_name: str,
    display_name: str, sub_description: str,
    group_level: int = 1, family_sharable: bool = False,
    review_note: str = "",
) -> str:
    """Composite: find/create subscription group + subscription + localization."""
    steps = {}

    # 1. Find or create group
    groups = _api("GET", f"/v1/apps/{app_id}/subscriptionGroups?limit=50")
    group_id = None
    if groups.get("data"):
        for g in groups["data"]:
            if g["attributes"].get("referenceName") == group_name:
                group_id = g["id"]
                steps["group"] = {"action": "found", "id": group_id}
                break
    if not group_id:
        grp = json.loads(_action_create_subscription_group(app_id, group_name))
        if not grp.get("ok"):
            return json.dumps({"ok": False, "step": "create_group", "error": grp})
        group_id = grp["group_id"]
        steps["group"] = {"action": "created", "id": group_id}

    # 2. Create subscription
    sub = json.loads(_action_create_subscription(
        group_id, product_id, ref_name, group_level, family_sharable, review_note
    ))
    steps["subscription"] = sub
    if not sub.get("ok"):
        return json.dumps({"ok": False, "step": "create_subscription", "error": sub, "steps": steps})
    subscription_id = sub["subscription_id"]

    # 3. Add localization
    loc = json.loads(_action_create_subscription_localization(
        subscription_id, display_name, sub_description
    ))
    steps["localization"] = loc

    return json.dumps({
        "ok": True,
        "subscription_id": subscription_id,
        "product_id": product_id,
        "group_id": group_id,
        "steps": steps,
    })


# ---------------------------------------------------------------------------
# In-App Purchase actions
# ---------------------------------------------------------------------------

IAP_TYPES = {"NON_CONSUMABLE", "CONSUMABLE", "NON_RENEWING_SUBSCRIPTION"}

def _action_list_iaps(app_id: str) -> str:
    result = _api("GET", f"/v1/apps/{app_id}/inAppPurchasesV2?limit=50")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    iaps = []
    for iap in result.get("data", []):
        a = iap["attributes"]
        iaps.append({
            "id": iap["id"],
            "name": a.get("name"),
            "productId": a.get("productId"),
            "type": a.get("inAppPurchaseType"),
            "state": a.get("state"),
            "reviewNote": a.get("reviewNote"),
        })
    return json.dumps({"ok": True, "iaps": iaps, "count": len(iaps)})


def _action_create_iap(app_id: str, product_id: str, ref_name: str,
                        iap_type: str = "NON_CONSUMABLE", review_note: str = "") -> str:
    iap_type = iap_type.upper()
    if iap_type not in IAP_TYPES:
        return json.dumps({"ok": False, "error": f"Invalid iap_type. Must be one of: {IAP_TYPES}"})

    payload = {
        "data": {
            "type": "inAppPurchases",
            "attributes": {
                "name": ref_name,
                "productId": product_id,
                "inAppPurchaseType": iap_type,
            },
            "relationships": {
                "app": {"data": {"type": "apps", "id": app_id}},
            },
        }
    }
    if review_note:
        payload["data"]["attributes"]["reviewNote"] = review_note

    result = _api("POST", "/v2/inAppPurchases", payload)
    if "ok" in result and not result["ok"]:
        return json.dumps(result)

    iap_data = result.get("data", {})
    return json.dumps({
        "ok": True,
        "iap_id": iap_data.get("id"),
        "productId": iap_data.get("attributes", {}).get("productId"),
        "state": iap_data.get("attributes", {}).get("state"),
    })


def _action_create_iap_localization(iap_id: str, display_name: str,
                                      iap_description: str, locale: str = "en-US") -> str:
    payload = {
        "data": {
            "type": "inAppPurchaseLocalizations",
            "attributes": {
                "name": display_name,
                "description": iap_description,
                "locale": locale,
            },
            "relationships": {
                "inAppPurchaseV2": {"data": {"type": "inAppPurchases", "id": iap_id}},
            },
        }
    }
    result = _api("POST", "/v1/inAppPurchaseLocalizations", payload)
    if "ok" in result and not result["ok"]:
        return json.dumps(result)

    loc_data = result.get("data", {})
    return json.dumps({
        "ok": True,
        "localization_id": loc_data.get("id"),
        "locale": loc_data.get("attributes", {}).get("locale"),
    })


def _action_set_iap_price(iap_id: str, price_usd: str) -> str:
    """Set IAP price. Looks up the matching price point for USD, then creates a schedule."""
    # Step 1: Get price points for USA
    result = _api("GET", f"/v2/inAppPurchases/{iap_id}/pricePoints?filter[territory]=USA&limit=200")
    if "ok" in result and not result["ok"]:
        return json.dumps(result)

    # Find matching price point
    target = float(price_usd)
    matching_point = None
    for pp in result.get("data", []):
        amount = pp.get("attributes", {}).get("customerPrice")
        if amount and abs(float(amount) - target) < 0.01:
            matching_point = pp["id"]
            break

    if not matching_point:
        # Return available prices for debugging
        available = []
        for pp in result.get("data", [])[:20]:
            amount = pp.get("attributes", {}).get("customerPrice")
            if amount:
                available.append(amount)
        return json.dumps({
            "ok": False,
            "error": f"No price point found for ${price_usd}",
            "available_usd_prices_sample": sorted(set(available)),
        })

    # Step 2: Create price schedule
    temp_id = "${manual-price}"
    payload = {
        "data": {
            "type": "inAppPurchasePriceSchedules",
            "relationships": {
                "inAppPurchase": {"data": {"type": "inAppPurchases", "id": iap_id}},
                "baseTerritory": {"data": {"type": "territories", "id": "USA"}},
                "manualPrices": {"data": [{"type": "inAppPurchasePrices", "id": temp_id}]},
            },
        },
        "included": [
            {
                "type": "inAppPurchasePrices",
                "id": temp_id,
                "relationships": {
                    "inAppPurchasePricePoint": {
                        "data": {"type": "inAppPurchasePricePoints", "id": matching_point},
                    },
                    "inAppPurchaseV2": {
                        "data": {"type": "inAppPurchases", "id": iap_id},
                    },
                },
            }
        ],
    }
    sched_result = _api("POST", "/v1/inAppPurchasePriceSchedules", payload)
    if "ok" in sched_result and not sched_result["ok"]:
        return json.dumps(sched_result)

    return json.dumps({"ok": True, "price_usd": price_usd, "price_point_id": matching_point})


def _action_submit_iap(iap_id: str) -> str:
    payload = {
        "data": {
            "type": "inAppPurchaseSubmissions",
            "relationships": {
                "inAppPurchaseV2": {"data": {"type": "inAppPurchases", "id": iap_id}},
            },
        }
    }
    result = _api("POST", "/v1/inAppPurchaseSubmissions", payload)
    if "ok" in result and not result["ok"]:
        return json.dumps(result)
    return json.dumps({"ok": True, "submitted": True})


def _action_create_iap_full(app_id: str, product_id: str, ref_name: str,
                              display_name: str, iap_description: str,
                              price_usd: str = "9.99",
                              iap_type: str = "NON_CONSUMABLE",
                              review_note: str = "",
                              submit: bool = False) -> str:
    """Composite: create IAP + localization + pricing + optional submit in one call."""
    steps = {}

    # Step 1: Create IAP
    create_raw = _action_create_iap(app_id, product_id, ref_name, iap_type, review_note)
    create = json.loads(create_raw)
    steps["create"] = create
    if not create.get("ok"):
        return json.dumps({"ok": False, "step": "create", "error": create, "steps": steps})
    iap_id = create["iap_id"]

    # Step 2: Add localization
    loc_raw = _action_create_iap_localization(iap_id, display_name, iap_description)
    loc = json.loads(loc_raw)
    steps["localization"] = loc
    if not loc.get("ok"):
        return json.dumps({"ok": False, "step": "localization", "error": loc, "steps": steps})

    # Step 3: Set price
    price_raw = _action_set_iap_price(iap_id, price_usd)
    price = json.loads(price_raw)
    steps["pricing"] = price
    if not price.get("ok"):
        return json.dumps({"ok": False, "step": "pricing", "error": price, "steps": steps})

    # Step 4: Optional submit
    if submit:
        sub_raw = _action_submit_iap(iap_id)
        sub = json.loads(sub_raw)
        steps["submit"] = sub

    return json.dumps({
        "ok": True,
        "iap_id": iap_id,
        "product_id": product_id,
        "price_usd": price_usd,
        "steps": steps,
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
    # Bundle ID registration
    identifier: Optional[str] = None,
    name: Optional[str] = None,
    platform: str = "IOS",
    # TestFlight
    group_id: Optional[str] = None,
    group_name: str = "Internal Testers",
    is_internal: bool = True,
    beta_description: Optional[str] = None,
    feedback_email: Optional[str] = None,
    email_addr: Optional[str] = None,
    # Diagnostics
    signature_id: Optional[str] = None,
    # In-App Purchases
    iap_id: Optional[str] = None,
    product_id: Optional[str] = None,
    iap_type: str = "NON_CONSUMABLE",
    display_name: Optional[str] = None,
    iap_description: Optional[str] = None,
    price_usd: str = "9.99",
    review_note: Optional[str] = None,
    locale: str = "en-US",
    submit_iap: bool = False,
    # Subscriptions
    subscription_id: Optional[str] = None,
    sub_description: Optional[str] = None,
    group_level: int = 1,
    family_sharable: bool = False,
) -> str:
    """
    App Store Connect — the WRITE side. Ships apps from CLI.

    Actions:
      READ:
        schema             — Return all ASC API schemas (age rating fields, categories, screenshot types)
        list_apps          — List all apps
        find_app           — Find app by bundle_id
        get_app            — Get app details + versions (needs app_id)
        get_version        — Get version details + localizations (needs version_id)
        get_builds         — List recent builds with TestFlight status (needs app_id)
        check_submission   — Check review submission status (needs app_id)
        list_beta_groups   — List TestFlight beta groups (needs app_id)
        list_beta_testers  — List TestFlight testers (needs app_id)

      WRITE:
        register_bundle_id — Register a new bundle ID (needs identifier + name, optional platform)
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

      TESTFLIGHT:
        create_beta_group   — Create a beta testing group (needs app_id + name)
        add_build_to_group  — Add build to beta group (needs group_id + build_id)
        add_beta_tester     — Add tester by email (needs app_id + email_addr, optional group_id)
        set_beta_whats_new  — Set "What to Test" for a build (needs build_id + whats_new)
        set_beta_app_info   — Set TestFlight app description + feedback email (needs app_id)

      DIAGNOSTICS:
        get_crash_signatures — Get crash/hang/launch signatures for a build (needs build_id)
        get_crash_logs       — Get crash log call stacks for a signature (needs signature_id)
        get_perf_metrics     — Get performance & power metrics for a build (needs build_id)
        get_beta_feedback    — Get TestFlight tester feedback for recent builds (needs app_id)
        diagnose_app         — Composite: all builds + crash signatures in one call (needs app_id)

      IN-APP PURCHASES:
        list_iaps           — List all IAP products (needs app_id)
        create_iap          — Create an IAP product (needs app_id + product_id + name, optional iap_type/review_note)
        create_iap_localization — Add display name + description for a locale (needs iap_id + display_name + iap_description)
        set_iap_price       — Set IAP price in USD (needs iap_id + price_usd)
        submit_iap_review   — Submit IAP for review (needs iap_id)
        create_iap_full     — One call: create + localize + price + optional submit (needs app_id + product_id + name + display_name + iap_description)

      PREFLIGHT:
        preflight           — Check submission readiness (needs app_id). Returns checklist of what's ready and what's blocking.

      AUTO-RENEWABLE SUBSCRIPTIONS:
        list_subscription_groups    — List subscription groups (needs app_id)
        create_subscription_group   — Create a subscription group (needs app_id + name)
        list_subscriptions          — List subscriptions in a group (needs group_id)
        create_subscription         — Create a subscription (needs group_id + product_id + name)
        create_subscription_localization — Add display name + description (needs subscription_id + display_name + sub_description)
        create_subscription_full    — One call: group + subscription + localization (needs app_id + group_name + product_id + name + display_name + sub_description)

      COMPOSITE (multi-step in one call):
        testflight_setup    — One call: encryption + beta info + what-to-test + group + assign build (needs app_id + build_id + whats_new)
        ship_app            — One call: find app + attach build + age rating + content rights (needs bundle_id)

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
        # --- Bundle ID ---
        elif action == "register_bundle_id":
            if not identifier or not name:
                return json.dumps({"ok": False, "error": "identifier (e.g. com.example.app) and name required"})
            return _action_register_bundle_id(identifier, name, platform)
        # --- TestFlight ---
        elif action == "list_beta_groups":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_list_beta_groups(app_id)
        elif action == "create_beta_group":
            if not app_id or not name:
                return json.dumps({"ok": False, "error": "app_id and name required"})
            return _action_create_beta_group(app_id, name, is_internal)
        elif action == "add_build_to_group":
            if not group_id or not build_id:
                return json.dumps({"ok": False, "error": "group_id and build_id required"})
            return _action_add_build_to_group(group_id, build_id)
        elif action == "add_beta_tester":
            if not app_id or not email_addr:
                return json.dumps({"ok": False, "error": "app_id and email_addr required"})
            return _action_add_beta_tester(app_id, email_addr, first_name, last_name, group_id)
        elif action == "list_beta_testers":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_list_beta_testers(app_id)
        elif action == "set_beta_whats_new":
            if not build_id or not whats_new:
                return json.dumps({"ok": False, "error": "build_id and whats_new required"})
            return _action_set_beta_whats_new(build_id, whats_new)
        elif action == "set_beta_app_info":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_set_beta_app_info(app_id, beta_description, feedback_email)
        # --- In-App Purchases ---
        elif action == "list_iaps":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_list_iaps(app_id)
        elif action == "create_iap":
            if not app_id or not product_id or not name:
                return json.dumps({"ok": False, "error": "app_id, product_id, and name required"})
            return _action_create_iap(app_id, product_id, name, iap_type, review_note or "")
        elif action == "create_iap_localization":
            if not iap_id or not display_name or not iap_description:
                return json.dumps({"ok": False, "error": "iap_id, display_name, and iap_description required"})
            return _action_create_iap_localization(iap_id, display_name, iap_description, locale)
        elif action == "set_iap_price":
            if not iap_id:
                return json.dumps({"ok": False, "error": "iap_id required"})
            return _action_set_iap_price(iap_id, price_usd)
        elif action == "submit_iap_review":
            if not iap_id:
                return json.dumps({"ok": False, "error": "iap_id required"})
            return _action_submit_iap(iap_id)
        elif action == "create_iap_full":
            if not app_id or not product_id or not name or not display_name or not iap_description:
                return json.dumps({"ok": False, "error": "app_id, product_id, name, display_name, and iap_description required"})
            return _action_create_iap_full(
                app_id, product_id, name, display_name, iap_description,
                price_usd, iap_type, review_note or "", submit_iap,
            )
        # --- Preflight ---
        elif action == "preflight":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_preflight(app_id)
        # --- Subscriptions ---
        elif action == "list_subscription_groups":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_list_subscription_groups(app_id)
        elif action == "create_subscription_group":
            if not app_id or not name:
                return json.dumps({"ok": False, "error": "app_id and name required"})
            return _action_create_subscription_group(app_id, name)
        elif action == "list_subscriptions":
            if not group_id:
                return json.dumps({"ok": False, "error": "group_id required"})
            return _action_list_subscriptions(group_id)
        elif action == "create_subscription":
            if not group_id or not product_id or not name:
                return json.dumps({"ok": False, "error": "group_id, product_id, and name required"})
            return _action_create_subscription(group_id, product_id, name, group_level, family_sharable, review_note or "")
        elif action == "create_subscription_localization":
            if not subscription_id or not display_name or not sub_description:
                return json.dumps({"ok": False, "error": "subscription_id, display_name, and sub_description required"})
            return _action_create_subscription_localization(subscription_id, display_name, sub_description, locale)
        elif action == "create_subscription_full":
            if not app_id or not product_id or not name or not display_name or not sub_description:
                return json.dumps({"ok": False, "error": "app_id, group_name, product_id, name, display_name, and sub_description required"})
            return _action_create_subscription_full(
                app_id, group_name, product_id, name, display_name, sub_description,
                group_level, family_sharable, review_note or "",
            )
        # --- Composites ---
        elif action == "testflight_setup":
            if not app_id or not build_id or not whats_new:
                return json.dumps({"ok": False, "error": "app_id, build_id, and whats_new required"})
            return _action_testflight_setup(app_id, build_id, whats_new, beta_description, feedback_email, group_name)
        elif action == "ship_app":
            if not bundle_id:
                return json.dumps({"ok": False, "error": "bundle_id required"})
            return _action_ship_app(bundle_id)
        # --- Diagnostics ---
        elif action == "get_crash_signatures":
            if not build_id:
                return json.dumps({"ok": False, "error": "build_id required"})
            return _action_get_crash_signatures(build_id)
        elif action == "get_crash_logs":
            if not signature_id:
                return json.dumps({"ok": False, "error": "signature_id required"})
            return _action_get_crash_logs(signature_id)
        elif action == "get_perf_metrics":
            if not build_id:
                return json.dumps({"ok": False, "error": "build_id required"})
            return _action_get_perf_metrics(build_id)
        elif action == "get_beta_feedback":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_get_beta_feedback(app_id)
        elif action == "diagnose_app":
            if not app_id:
                return json.dumps({"ok": False, "error": "app_id required"})
            return _action_diagnose_app(app_id)
        else:
            return json.dumps({
                "ok": False,
                "error": f"Unknown action: {action}",
                "actions": "schema | list_apps | find_app | get_app | get_version | get_builds | check_submission | preflight | list_beta_groups | list_beta_testers | register_bundle_id | upload_metadata | upload_app_info | set_age_rating | set_copyright | set_content_rights | set_encryption | set_pricing_free | attach_build | create_review_detail | upload_screenshots | submit_for_review | create_beta_group | add_build_to_group | add_beta_tester | set_beta_whats_new | set_beta_app_info | list_iaps | create_iap | create_iap_localization | set_iap_price | submit_iap_review | create_iap_full | list_subscription_groups | create_subscription_group | list_subscriptions | create_subscription | create_subscription_localization | create_subscription_full | testflight_setup | ship_app | get_crash_signatures | get_crash_logs | get_perf_metrics | get_beta_feedback | diagnose_app",
            })
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e)})


if __name__ == "__main__":
    mcp.run()
