# asc-mcp

**App Store Connect MCP Server — the WRITE side.**

Every other ASC MCP can list your apps. This one **ships** them.

One tool, 18 actions. Metadata, screenshots, age rating, pricing, review submission — all from your AI agent.

## Why This Exists

Existing ASC MCP servers ([JoshuaRileyDev](https://github.com/JoshuaRileyDev/app-store-connect-mcp-server) 288 stars, [SardorbekR](https://github.com/SardorbekR/appstore-connect-mcp) 13 stars) are **read-heavy, write-light**. They can list apps and manage TestFlight. None can submit for review.

We built this after shipping an iOS app entirely from Claude Code's CLI — and burning ~15 API calls just discovering age rating field types. The schemas are now baked in.

## What It Does

| Action | What |
|--------|------|
| `schema` | Returns all ASC API schemas — age rating fields, categories, screenshot types. **Call this first.** |
| `list_apps` | List all apps |
| `find_app` | Find app by bundle ID |
| `get_app` | App details + versions |
| `get_version` | Version details + localizations |
| `get_builds` | Recent builds + processing state |
| `upload_metadata` | Description, keywords, promo text, support URL, what's new |
| `upload_app_info` | Subtitle, privacy URL, categories |
| `set_age_rating` | All 22 fields in one call — defaults to 4+ (NONE/false) |
| `set_copyright` | Copyright text on version |
| `set_content_rights` | Third-party content declaration |
| `set_encryption` | Export compliance (most apps: `uses_non_exempt=false`) |
| `set_pricing_free` | Set price to FREE |
| `attach_build` | Attach a processed build to a version |
| `create_review_detail` | Reviewer contact info + notes |
| `upload_screenshots` | Upload screenshots with auto-cleanup of existing sets |
| `submit_for_review` | Full 3-step submission: create → add version → confirm |
| `check_submission` | Check review status |

## Schemas Baked In

The stuff that wastes tokens if you don't know it:

- **Age rating**: 13 enum fields (`NONE`/`INFREQUENT_OR_MILD`/`FREQUENT_OR_INTENSE`) + 9 boolean fields. ALL required in one PATCH call.
- **Categories**: String IDs like `TRAVEL`, `SOCIAL_NETWORKING` — not UUIDs.
- **Screenshot types**: `iphone_67` → `APP_IPHONE_67` (1290x2796), etc.
- **Phone format**: Must be international: `+44 844 209 0611`
- **Privacy labels**: No API — must use ASC web UI (we tell you this upfront instead of letting you waste calls discovering it).

## Setup

### 1. Get an API Key

App Store Connect → Users and Access → Integrations → Keys → Generate.

You need:
- **Key ID** (from the key name, e.g., `V82Q36H9CR`)
- **Issuer ID** (UUID at the top of the Keys page)
- **`.p8` key file** (download once, save to `~/private_keys/`)

### 2. Install

Using `uv` (recommended):
```bash
cd /path/to/asc-mcp
uv venv && uv pip install fastmcp PyJWT cryptography
```

Or with pip:
```bash
pip install fastmcp PyJWT cryptography
```

### 3. Configure

Add to your `.mcp.json` (Claude Code, Cursor, etc.):

**With uv (recommended):**
```json
{
  "mcpServers": {
    "asc": {
      "command": "/path/to/asc-mcp/.venv/bin/python3",
      "args": ["/path/to/asc-mcp/server.py"],
      "env": {
        "ASC_KEY_ID": "YOUR_KEY_ID",
        "ASC_ISSUER_ID": "YOUR_ISSUER_ID",
        "ASC_KEY_PATH": "~/private_keys/AuthKey_XXXX.p8"
      }
    }
  }
}
```

**With system Python:**
```json
{
  "mcpServers": {
    "asc": {
      "command": "python3",
      "args": ["/path/to/asc-mcp/server.py"],
      "env": {
        "ASC_KEY_ID": "YOUR_KEY_ID",
        "ASC_ISSUER_ID": "YOUR_ISSUER_ID",
        "ASC_KEY_PATH": "~/private_keys/AuthKey_XXXX.p8"
      }
    }
  }
}
```

If your key is in `~/private_keys/AuthKey_*.p8`, Key ID and path are auto-discovered. You still need `ASC_ISSUER_ID`.

## Example: Ship an App

```
Agent: asc action=schema
Agent: asc action=find_app bundle_id=com.example.myapp
Agent: asc action=upload_metadata version_id=XXX description="My app" keywords="app,cool"
Agent: asc action=set_age_rating app_id=XXX
Agent: asc action=set_pricing_free app_id=XXX
Agent: asc action=upload_screenshots version_id=XXX display_type=iphone_67 screenshot_paths=["/path/1.png","/path/2.png"]
Agent: asc action=attach_build version_id=XXX build_id=YYY
Agent: asc action=create_review_detail version_id=XXX first_name=John last_name=Doe phone="+1 555 123 4567" email=john@example.com notes="Tap Demo to see sample data"
Agent: asc action=submit_for_review app_id=XXX version_id=XXX
```

## Known Limitations

- **Privacy nutrition labels** cannot be set via the ASC API. You must use the [App Store Connect web UI](https://appstoreconnect.apple.com).
- **IPA upload** is done via `xcrun altool`, not this MCP (Apple's Transporter handles binary upload, not the REST API).
- **Paid apps**: Only `set_pricing_free` is implemented. Paid tiers need price point lookup per territory.

## License

MIT
