# Testing Twiggy MCP with MCP Inspector

The Twiggy MCP server speaks **Streamable HTTP** at exactly `/mcp`.

## Prerequisites

1. Commerce API running (Stage 2):

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

2. MCP server running (Stage 3):

```bash
python -m mcp_server.server
# or: python -m uvicorn mcp_server.server:app --host 127.0.0.1 --port 8001
```

MCP endpoint: `http://127.0.0.1:8001/mcp`

3. Mint a user bearer token from the commerce API:

```bash
curl -s -X POST http://127.0.0.1:8000/api/eval/token ^
  -H "Content-Type: application/json" ^
  -d "{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Bengaluru\"}"
```

Copy `access_token` from the JSON response.

## Launch MCP Inspector

With the official SDK CLI (requires Node/`npx`):

```bash
npx @modelcontextprotocol/inspector
```

Or via the SDK helper (stdio wrapper — prefer HTTP for this project):

```bash
python -m mcp dev mcp_server/server.py
```

## Inspector settings (Streamable HTTP)

| Setting | Value |
|---------|--------|
| Transport Type | **Streamable HTTP** |
| URL | `http://127.0.0.1:8001/mcp` |
| Bearer Token (optional) | paste `access_token` |

If you set the Inspector **Bearer Token**, tools can omit `access_token` and will read `Authorization: Bearer …` from the HTTP request.

Otherwise, pass `access_token` on every tool call.

## Suggested manual flow

1. **search_restaurants** — `city=Bengaluru`, `veg=true`
2. **get_menu** — `restaurant_id=R001`
3. **add_to_cart** — `dish_id=D0001`, `quantity=1`
4. **view_cart**
5. **preview_order** — copy `confirmation_id`
6. **place_order** — paste `confirmation_id` (set `high_value_confirmed=true` if total > 2000)
7. **track_order** — use returned order `id`
8. **cancel_order** — only works before `OUT_FOR_DELIVERY`

## Notes

- Diet, allergen, closed-restaurant, ownership, and ₹2000 confirmation rules are enforced by the FastAPI backend; the MCP layer only proxies.
- A `confirmation_id` is **single-use**. Reusing it returns `confirmation_expired`.
- Changing the cart after preview invalidates the confirmation (stale → expired).
