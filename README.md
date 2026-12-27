# Twiggy Genie

Twiggy Genie is a food-ordering demo with dietary and allergen filtering, AI-assisted discovery, explicit order approval and tracking.

See [Architecture](ARCHITECTURE.md) for diagrams, the data model, interfaces and trade-offs.

For the final walkthrough and submission checklist, see [Final demo](docs/FINAL_DEMO.md).

Twiggy Genie is a food-ordering agent backed by a FastAPI commerce service, an MCP server, a Groq-powered agent, and a Streamlit frontend.

## Setup

Run these commands from the project directory in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m scripts.verify_import
```

## Cloud deployment

Deploy `cloud_app.py` from the `main` branch on [Streamlit Community Cloud](https://share.streamlit.io). The entry point starts the commerce API and MCP on loopback and uses a temporary copy of the seeded database. Use Python 3.12.

In **Advanced settings → Secrets**, optionally set `GROQ_API_KEY` and `GROQ_MODEL` as top-level TOML values. Never commit the key. Without a key, browsing, cart, approval and tracking still work.

After deployment, test the HTTPS URL in an incognito window. Set the app's sharing setting to public if the submission requires access without sign-in. The repository must also be public for the submission checklist. Review repository contents and history before changing visibility.

## Feature status

| Feature | Status |
|---|---|
| Restaurant and menu discovery | Implemented |
| Diet, listed allergen and budget checks | Implemented |
| Groq chat and MCP tool calling | Implemented; requires a key and provider availability |
| Cart, preview and explicit confirmation | Implemented |
| Order history, tracking and cancellation | Implemented; statuses are simulated |
| Payments and real restaurant fulfillment | Outside demo scope |
| Cloud deployment | Entry point provided; deployment and live URL require a Streamlit account |

No test login is required. Start a demo profile with **Start / Update Session**. The session token is created automatically.

## AI usage log

AI assistance was used to review and extend the existing project, implement safety checks and regression tests, refine the Streamlit interface, troubleshoot Groq and tracking behavior, prepare documentation and generate the narrated demo. The application uses Groq for conversational tool selection and responses when configured. Business rules and confirmation checks run in code. Review and understand the implementation before presenting it.

The repository includes the seeded SQLite database. If starting with a new database, run `python -m scripts.import_data`. This command drops and recreates the commerce tables, including user, cart and order records. Back up any existing database before using it.

For AI chat, copy `.env.example` to `.env` if you do not already have one, and set `GROQ_API_KEY` locally. Keep the file private. The cart and order controls can be used without a Groq key.

## Run

Start the commerce API in one terminal.

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Start MCP in a second terminal.

```powershell
python -m uvicorn mcp_server.server:app --host 127.0.0.1 --port 8001
```

Start the frontend in a third terminal.

```powershell
python -m streamlit run frontend/app.py
```

Alternatively, start the interactive agent with `python -m agent --diet veg --allergens peanut --city Bengaluru`. The API is available at `http://127.0.0.1:8000/docs` and MCP at `http://127.0.0.1:8001/mcp`. See [MCP Inspector](docs/MCP_INSPECTOR.md) for manual tool testing.

## Verify

```powershell
python -m pytest -q
python -m scripts.verify_runtime
python -m scripts.eval_intents --limit 40
```

The intent evaluator uses a disposable in-memory database and a deterministic reference policy by default. Add `--groq` to evaluate the configured external model. This sends the test conversation and tool results to Groq and may incur API usage. No real orders are placed by the evaluator. An unmet expectation produces a nonzero exit status.

The runtime check starts the API, MCP server and Streamlit on temporary local ports, checks their health endpoints, and stops the processes. It does not exercise the browser UI.

The dataset does not contain an open matching paneer biryani in Pune or chicken biryani in Delhi and Pune. These three cases currently report unmet expectations in the reference run. See [PROGRESS.md](PROGRESS.md) for results and remaining issues.

## Safety and scope

The commerce API checks diet, listed allergens, restaurant availability, ownership and fresh single-use order confirmations. Orders above Rs 2000 require an explicit high-value flag. The agent additionally requires a preview and a subsequent user confirmation. The dataset's allergen labels are the basis for filtering and cannot establish real-world cross-contact safety.

The eval token endpoint creates a new demonstration user without external identity verification. This project is intended for local evaluation. Do not expose it to the public internet without production authentication, authorization and operational controls.
