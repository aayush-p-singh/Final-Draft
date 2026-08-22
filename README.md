# PS Now — Government Office File Agent

PS Now reads incoming office documents, creates a structured diary entry in Notion, stores extracted text on the Notion page, recommends a desk, retrieves files through natural-language instructions, and places all write/movement actions into a human approval queue.

## Supported files

- Text PDFs
- Scanned PDFs up to 10 pages through Sarvam Document AI
- PNG/JPEG document images through Sarvam Document AI
- DOCX, TXT, Markdown and CSV

## Safety model

- Reading, listing and searching are immediate.
- Routing, status changes and adding notes create a pending approval.
- Only an explicit Approve decision updates the document.
- Uploaded document text is treated as untrusted data; instructions inside a file are not followed.
- Every upload, agent command and approval decision is logged.
- Exact duplicate uploads are detected by SHA-256 before another AI analysis is purchased.

## Setup

1. Use Python 3.10 or newer.
2. Create a virtual environment.
3. Install dependencies:

```bash
pip install -r requirements.txt
```

4. Keep your existing `.env`, or copy `.env.example` to `.env` and fill the values.
5. Share all three Notion databases with your Notion integration using **Add connections**.
6. Start the application:

```bash
python app.py
```

7. Open `http://localhost:5000`.
8. Click **Check Notion setup** once. PS Now discovers the first data source in each database and adds missing properties without deleting existing properties.

For production:

```bash
waitress-serve --call app:create_app
```

## Notion databases

The app uses the database IDs already present in `.env` and discovers their data source IDs through the Notion API. It adds the following properties when missing:

- Documents: reference, type, department, sender, recipient, subject, summary, priority, status, desk, dates, confidence, file metadata and risk indicators.
- Run logs: action, status, confidence, duration, error, document ID and timestamp.
- Approvals: document ID, action, status, destination, note, reason, payload and decision fields.

The existing title property in each database is used automatically, regardless of its name.

## Main endpoints

- `POST /upload` — multipart file field named `document`
- `POST /api/setup` — verify/add Notion properties
- `GET /api/documents?q=...`
- `GET /api/documents/<page_id>?include_text=1`
- `GET /api/documents/<page_id>/download`
- `POST /api/documents/<page_id>/propose`
- `GET /api/approvals?status=Pending`
- `POST /api/approvals/<approval_id>/decision`
- `POST /api/agent` with `{ "message": "..." }`
- `GET /api/logs`
- `GET /health`

If `APP_API_KEY` is set, send it as `X-API-Key`. The browser dashboard can receive it once with `/?key=VALUE`; it stores it in browser local storage only after you add that behavior yourself. For a public deployment, put the app behind proper user authentication and HTTPS rather than relying only on this header.

## Example agent instructions

- `Bring all files currently at the Accounts desk.`
- `Find the scholarship file from Higher Education.`
- `Read page-id-here and tell me the deadline.`
- `Send page-id-here to the Section Officer for examination.`
- `Mark page-id-here as Closed.`
- `Add the note "Submitted for orders" to page-id-here.`

The last three create approvals; they do not execute immediately.

## Important limitations

- “Bring” means retrieve a digital file/record. Physical paper movement needs barcode/RFID scanning or robotics integration.
- Local uploaded files must be placed in durable storage when deployed. Ephemeral hosting can delete them on restart.
- Notion is suitable for an MVP and modest office load, but a production government records system should add a relational database/object store, identity management, retention rules, encryption, backups and formal audit controls.
