# Twiggy Genie final demo

## Start locally

Open three PowerShell terminals in the same project folder. Activate the virtual environment in each if you installed dependencies there.

```powershell
cd "C:\path\to\twiggy-genie"
```

Terminal 1 — commerce API

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 — MCP

```powershell
python -m uvicorn mcp_server.server:app --host 127.0.0.1 --port 8001
```

Terminal 3 — interface

```powershell
python -m streamlit run frontend/app.py
```

Open http://localhost:8501. AI chat needs a locally configured Groq key in `.env`. Keep that file private. Browse and cart controls can be demonstrated without the key.

## Suggested five-minute walkthrough

1. Choose a diet, allergens, city and budget, then select **Start / Update Session**.
2. In **Discover**, search for restaurants and inspect the filtered menu.
3. Add a dish to the cart. Review the items and subtotal.
4. Select **Preview Order**, review the total and explicitly confirm the demo order.
5. Select **Load my orders** and refresh the selected order to demonstrate tracking.
6. If appropriate, cancel a disposable demo order before it reaches out for delivery.
7. If Groq is configured and available, ask Genie chat for dishes within the profile constraints. The agent may encounter provider rate limits.

## Verification and handoff

From the project folder, run

```powershell
python -m pytest -q
python -m scripts.verify_import
python -m scripts.verify_runtime
```

The optional reference intent evaluation is `python -m scripts.eval_intents --limit 40`. See `PROGRESS.md` for the documented dataset gaps and evaluation results.

Before sharing, include source, the seeded database, requirements, README, progress, docs and tests. Exclude `.env`, virtual environments, caches and private credentials. Check the archive contents before uploading. The service uses local demonstration authentication and dataset allergen labels, so it is unsuitable for public deployment without further security work.
