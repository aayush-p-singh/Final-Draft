import hmac
import os
import time
import uuid
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from ai_analyzer import analyze_notice
from config import Config
from document_reader import DocumentReadError, read_document
from notion_writer import NotionError, init_notion
from office_agent import OfficeAgent

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "docx", "txt", "md", "csv"}


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    store = init_notion(config_class)
    agent = OfficeAgent(store, config_class)

    def allowed_file(filename):
        return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

    def api_key_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            expected = config_class.APP_API_KEY
            if expected:
                supplied = request.headers.get("X-API-Key", "")
                if not hmac.compare_digest(supplied, expected):
                    return jsonify({"error": "Unauthorized"}), 401
            return view(*args, **kwargs)
        return wrapped

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_):
        return jsonify({"error": f"File exceeds the {config_class.MAX_CONTENT_LENGTH // (1024 * 1024)} MB limit"}), 413

    @app.errorhandler(NotionError)
    def notion_error(exc):
        return jsonify({"error": str(exc), "service": "notion"}), 502

    @app.route("/")
    def home():
        return render_template("index.html")

    @app.route("/health")
    def health():
        return jsonify({
            "status": "ok", "service": "psnow-office-agent",
            "sarvam_configured": bool(config_class.SARVAM_API_KEY),
            "notion_configured": store.configured(),
        })

    @app.route("/api/setup", methods=["POST"])
    @api_key_required
    def setup():
        return jsonify({"message": "Notion schemas checked", "result": store.bootstrap()})

    @app.route("/upload", methods=["POST"])
    @api_key_required
    def upload_document():
        started = time.time()
        if "document" not in request.files:
            return jsonify({"error": "No file part named 'document'"}), 400
        uploaded = request.files["document"]
        if not uploaded.filename:
            return jsonify({"error": "No selected file"}), 400
        if not allowed_file(uploaded.filename):
            return jsonify({"error": f"Allowed types: {', '.join(sorted(ALLOWED_EXTENSIONS))}"}), 400

        original = secure_filename(uploaded.filename)
        extension = Path(original).suffix.lower()
        stored_filename = f"{uuid.uuid4().hex}{extension}"
        filepath = Path(app.config["UPLOAD_FOLDER"]) / stored_filename
        uploaded.save(filepath)

        try:
            read = read_document(str(filepath), original, config_class)
            if not config_class.ALLOW_DUPLICATE_UPLOADS:
                existing = store.find_document_by_hash(read.sha256)
                if existing:
                    filepath.unlink(missing_ok=True)
                    duration_ms = int((time.time() - started) * 1000)
                    store.create_run_log("Upload duplicate", "Success", duration_ms=duration_ms, document_page_id=existing["id"])
                    return jsonify({
                        "message": "This exact file is already in the register",
                        "duplicate": True,
                        "document": existing,
                        "duration_ms": duration_ms,
                    }), 200
            analysis = analyze_notice(
                read.text, original, config_class.SARVAM_API_KEY,
                config_class.SARVAM_MODEL, config_class.MAX_ANALYSIS_CHARS,
            )
            file_info = {
                "original_filename": original,
                "stored_filename": stored_filename,
                "sha256": read.sha256,
                "mime_type": read.mime_type,
                "read_method": read.method,
                "page_count": read.page_count,
            }
            page = store.create_document(analysis, file_info, read.text)
            duration_ms = int((time.time() - started) * 1000)
            store.create_run_log("Upload", "Success", analysis.get("confidence"), duration_ms=duration_ms, document_page_id=page["id"])
            return jsonify({
                "message": "Document read, analyzed, and entered in Notion",
                "document_page_id": page["id"], "notion_url": page.get("url"),
                "filename": original, "stored_filename": stored_filename,
                "read_method": read.method, "warnings": read.warnings,
                "analysis": analysis, "duration_ms": duration_ms,
            }), 201
        except DocumentReadError as exc:
            if not config_class.KEEP_FAILED_UPLOADS:
                filepath.unlink(missing_ok=True)
            try: store.create_run_log("Upload", "Failed", error=str(exc), duration_ms=int((time.time() - started) * 1000))
            except Exception: pass
            return jsonify({"error": str(exc)}), 422
        except Exception as exc:
            if not config_class.KEEP_FAILED_UPLOADS:
                filepath.unlink(missing_ok=True)
            try: store.create_run_log("Upload", "Failed", error=str(exc), duration_ms=int((time.time() - started) * 1000))
            except Exception: pass
            app.logger.exception("Upload failed")
            return jsonify({"error": "Document processing failed", "details": str(exc)}), 500

    @app.route("/api/documents")
    @api_key_required
    def documents():
        query = request.args.get("q", "").strip()
        data = store.search_documents(query) if query else store.query("documents", 100)
        return jsonify({"documents": data, "count": len(data)})

    @app.route("/api/documents/<page_id>")
    @api_key_required
    def document_detail(page_id):
        page = store.get_page(page_id)
        data = store.page_to_dict(page, "documents")
        if request.args.get("include_text") == "1":
            data["content"] = store.get_page_text(page_id)
        return jsonify(data)

    @app.route("/api/documents/<page_id>/download")
    @api_key_required
    def download_document(page_id):
        document = store.page_to_dict(store.get_page(page_id), "documents")
        stored = os.path.basename(document.get("Stored Filename") or "")
        if not stored:
            return jsonify({"error": "No local file is associated with this record"}), 404
        return send_from_directory(app.config["UPLOAD_FOLDER"], stored, as_attachment=True, download_name=document.get("Original Filename") or stored)

    @app.route("/api/documents/<page_id>/propose", methods=["POST"])
    @api_key_required
    def propose(page_id):
        body = request.get_json(silent=True) or {}
        action = body.get("action")
        if action not in {"route_document", "change_status", "add_note"}:
            return jsonify({"error": "Unsupported action"}), 400
        store.get_page(page_id)
        approval = store.create_approval(
            page_id, action, body.get("target_desk", ""), body.get("status", ""),
            body.get("note", ""), body.get("reason", ""), body,
        )
        return jsonify({"message": "Action submitted for approval", "approval_page_id": approval["id"], "notion_url": approval.get("url")}), 201

    @app.route("/api/approvals")
    @api_key_required
    def approvals():
        data = store.query("approvals", 100)
        status = request.args.get("status")
        if status:
            data = [item for item in data if item.get("Status") == status]
        return jsonify({"approvals": data, "count": len(data)})

    @app.route("/api/approvals/<approval_id>/decision", methods=["POST"])
    @api_key_required
    def approval_decision(approval_id):
        body = request.get_json(silent=True) or {}
        decision = str(body.get("decision", "")).lower()
        if decision not in {"approve", "reject"}:
            return jsonify({"error": "decision must be 'approve' or 'reject'"}), 400
        result = store.decide_approval(approval_id, decision, body.get("note", ""))
        store.create_run_log("Approval decision", "Success", document_page_id=result["document_page_id"])
        return jsonify(result)

    @app.route("/api/logs")
    @api_key_required
    def logs():
        data = store.query("runlogs", 100)
        return jsonify({"logs": data, "count": len(data)})

    @app.route("/api/agent", methods=["POST"])
    @api_key_required
    def run_agent():
        body = request.get_json(silent=True) or {}
        message = str(body.get("message", "")).strip()
        if not message:
            return jsonify({"error": "message is required"}), 400
        started = time.time()
        try:
            result = agent.handle(message)
            store.create_run_log("Agent command", "Success", duration_ms=int((time.time() - started) * 1000))
            return jsonify(result)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 409
        except Exception as exc:
            try: store.create_run_log("Agent command", "Failed", error=str(exc), duration_ms=int((time.time() - started) * 1000))
            except Exception: pass
            app.logger.exception("Agent command failed")
            return jsonify({"error": "Agent command failed", "details": str(exc)}), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
