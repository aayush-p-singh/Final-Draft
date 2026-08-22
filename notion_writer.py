import json
import threading
import time
import math
import re
from datetime import datetime, timezone

import requests


class NotionError(RuntimeError):
    pass


DOCUMENT_SCHEMA = {
    "Reference No": {"rich_text": {}},
    "Document Type": {"select": {}},
    "Department": {"select": {}},
    "Sender": {"rich_text": {}},
    "Recipient": {"rich_text": {}},
    "Subject": {"rich_text": {}},
    "Summary": {"rich_text": {}},
    "Priority": {"select": {"options": [{"name": x} for x in ["Low", "Normal", "High", "Urgent"]]}},
    "Status": {"select": {"options": [{"name": x} for x in ["Received", "Under Review", "Pending Approval", "Forwarded", "Returned", "Closed"]]}},
    "Current Desk": {"rich_text": {}},
    "Received Date": {"date": {}},
    "Due Date": {"date": {}},
    "Confidence": {"number": {"format": "percent"}},
    "Language": {"select": {}},
    "File Hash": {"rich_text": {}},
    "Stored Filename": {"rich_text": {}},
    "Original Filename": {"rich_text": {}},
    "Read Method": {"select": {}},
    "Page Count": {"number": {}},
    "Required Action": {"rich_text": {}},
    "Sensitive Data": {"checkbox": {}},
    "Risk Flags": {"rich_text": {}},
}

RUNLOG_SCHEMA = {
    "Action": {"select": {}},
    "Status": {"select": {"options": [{"name": "Success"}, {"name": "Failed"}]}},
    "Confidence": {"number": {"format": "percent"}},
    "Duration (ms)": {"number": {}},
    "Error": {"rich_text": {}},
    "Document Page ID": {"rich_text": {}},
    "Timestamp": {"date": {}},
}

APPROVAL_SCHEMA = {
    "Document Page ID": {"rich_text": {}},
    "Action": {"select": {}},
    "Status": {"select": {"options": [{"name": "Pending"}, {"name": "Approved"}, {"name": "Rejected"}]}},
    "Target Desk": {"rich_text": {}},
    "Target Status": {"rich_text": {}},
    "Note": {"rich_text": {}},
    "Reason": {"rich_text": {}},
    "Payload": {"rich_text": {}},
    "Created At": {"date": {}},
    "Decided At": {"date": {}},
    "Decision Note": {"rich_text": {}},
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _plain_text(items):
    return "".join(item.get("plain_text", "") for item in (items or []))


def _chunk(text: str, size: int = 1800):
    text = str(text or "")
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


class NotionStore:
    def __init__(self, config):
        self.config = config
        self.base_url = "https://api.notion.com/v1"
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {config.NOTION_TOKEN}",
            "Notion-Version": config.NOTION_VERSION,
            "Content-Type": "application/json",
        })
        self._cache = {}
        self._lock = threading.Lock()

    def configured(self):
        return bool(self.config.NOTION_TOKEN and self.config.DOCUMENTS_DB_ID and self.config.RUNLOGS_DB_ID and self.config.APPROVALS_DB_ID)

    def _request(self, method, path, **kwargs):
        if not self.config.NOTION_TOKEN:
            raise NotionError("NOTION_TOKEN is not configured")
        url = f"{self.base_url}{path}"
        response = None
        for attempt in range(4):
            try:
                response = self.session.request(method, url, timeout=45, **kwargs)
            except requests.RequestException as exc:
                # Retrying a POST after an unknown network failure can create duplicate pages.
                if method.upper() == "GET" and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise NotionError(f"Notion request failed: {exc}") from exc
            if response.status_code == 429 and attempt < 3:
                try:
                    delay = float(response.headers.get("Retry-After", 1))
                except ValueError:
                    delay = 1
                time.sleep(max(delay, 0.25))
                continue
            if response.status_code in {502, 503, 504} and method.upper() in {"GET", "PATCH"} and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            break
        if response is None or not response.ok:
            try:
                detail = response.json() if response is not None else "No response"
            except ValueError:
                detail = response.text
            code = response.status_code if response is not None else "network"
            raise NotionError(f"Notion API {code}: {detail}")
        return response.json() if response.content else {}

    def _ids(self, kind):
        mapping = {
            "documents": (self.config.DOCUMENTS_DB_ID, self.config.DOCUMENTS_DATA_SOURCE_ID),
            "runlogs": (self.config.RUNLOGS_DB_ID, self.config.RUNLOGS_DATA_SOURCE_ID),
            "approvals": (self.config.APPROVALS_DB_ID, self.config.APPROVALS_DATA_SOURCE_ID),
        }
        return mapping[kind]

    def data_source_id(self, kind):
        database_id, explicit = self._ids(kind)
        if explicit:
            return explicit.replace("-", "")
        key = f"ds:{kind}"
        if key in self._cache:
            return self._cache[key]
        if not database_id:
            raise NotionError(f"{kind.upper()} database ID is not configured")
        data = self._request("GET", f"/databases/{database_id.replace('-', '')}")
        sources = data.get("data_sources", [])
        if not sources:
            raise NotionError(f"The {kind} Notion database has no data source")
        self._cache[key] = sources[0]["id"]
        return sources[0]["id"]

    def schema(self, kind, refresh=False):
        key = f"schema:{kind}"
        if not refresh and key in self._cache:
            return self._cache[key]
        data = self._request("GET", f"/data_sources/{self.data_source_id(kind)}")
        self._cache[key] = data.get("properties", {})
        return self._cache[key]

    def title_property(self, kind):
        for name, prop in self.schema(kind).items():
            if prop.get("type") == "title":
                return name
        raise NotionError(f"The {kind} data source has no title property")

    def ensure_schema(self, kind, desired):
        current = self.schema(kind, refresh=True)
        missing = {}
        aliases = {}
        for logical_name, definition in desired.items():
            expected_type = next(iter(definition.keys()))
            existing = current.get(logical_name)
            actual_name = logical_name
            if existing and existing.get("type") != expected_type:
                actual_name = f"PS {logical_name}"
                aliases[logical_name] = actual_name
            if actual_name not in current:
                missing[actual_name] = definition
        if missing:
            self._request("PATCH", f"/data_sources/{self.data_source_id(kind)}", json={"properties": missing})
            current = self.schema(kind, refresh=True)
        self._cache[f"aliases:{kind}"] = aliases
        return {"kind": kind, "added": list(missing.keys()), "aliases": aliases, "data_source_id": self.data_source_id(kind)}

    def resolve_property(self, kind, logical_name):
        schema = self.schema(kind)
        desired_map = {"documents": DOCUMENT_SCHEMA, "runlogs": RUNLOG_SCHEMA, "approvals": APPROVAL_SCHEMA}
        definition = desired_map.get(kind, {}).get(logical_name, {})
        expected_type = next(iter(definition.keys()), None)
        direct = schema.get(logical_name)
        if direct and (expected_type is None or direct.get("type") == expected_type):
            return logical_name
        alias = f"PS {logical_name}"
        if alias in schema:
            return alias
        return logical_name

    def bootstrap(self):
        if not self.config.AUTO_BOOTSTRAP_NOTION:
            return {"auto_bootstrap": False}
        with self._lock:
            return {
                "documents": self.ensure_schema("documents", DOCUMENT_SCHEMA),
                "runlogs": self.ensure_schema("runlogs", RUNLOG_SCHEMA),
                "approvals": self.ensure_schema("approvals", APPROVAL_SCHEMA),
            }

    def _rich(self, value):
        if value is None or str(value) == "":
            return {"rich_text": []}
        return {"rich_text": [{"type": "text", "text": {"content": part}} for part in _chunk(value)[:10]]}

    def _title(self, value):
        return {"title": [{"type": "text", "text": {"content": str(value or "Untitled")[:1900]}}]}

    def _select(self, value):
        return {"select": {"name": str(value)[:100]}} if value else {"select": None}

    def _date(self, value):
        return {"date": {"start": value}} if value else {"date": None}

    def _number(self, value):
        return {"number": value if isinstance(value, (int, float)) else None}

    def _checkbox(self, value):
        return {"checkbox": bool(value)}

    def _typed_property(self, prop_type, value):
        if prop_type == "rich_text": return self._rich(value)
        if prop_type == "title": return self._title(value)
        if prop_type == "select": return self._select(value)
        if prop_type == "status": return {"status": {"name": str(value)[:100]}} if value else {"status": None}
        if prop_type == "date": return self._date(value)
        if prop_type == "number": return self._number(value)
        if prop_type == "checkbox": return self._checkbox(value)
        if prop_type == "url": return {"url": value or None}
        return None

    def _properties(self, kind, values, title):
        schema = self.schema(kind)
        title_name = self.title_property(kind)
        props = {title_name: self._title(title)}
        for logical_name, value in values.items():
            name = self.resolve_property(kind, logical_name)
            if name not in schema or name == title_name:
                continue
            typed = self._typed_property(schema[name].get("type"), value)
            if typed is not None:
                props[name] = typed
        return props

    def _create_page(self, kind, title, values, children=None):
        payload = {
            "parent": {"type": "data_source_id", "data_source_id": self.data_source_id(kind)},
            "properties": self._properties(kind, values, title),
        }
        if children:
            payload["children"] = children[:100]
        return self._request("POST", "/pages", json=payload)

    def _paragraph_blocks(self, text, heading=None, max_chars=90000):
        blocks = []
        if heading:
            blocks.append({"object": "block", "type": "heading_2", "heading_2": {"rich_text": [{"type": "text", "text": {"content": heading}}]}})
        for part in _chunk(str(text or "")[:max_chars]):
            blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": [{"type": "text", "text": {"content": part}}]}})
        return blocks

    def append_text(self, page_id, text, heading=None):
        blocks = self._paragraph_blocks(text, heading, self.config.MAX_NOTION_TEXT_CHARS)
        for index in range(0, len(blocks), 100):
            self._request("PATCH", f"/blocks/{page_id}/children", json={"children": blocks[index:index + 100]})

    def create_document(self, analysis, file_info, extracted_text):
        if self.config.AUTO_BOOTSTRAP_NOTION:
            self.bootstrap()
        title = analysis.get("subject") or file_info["original_filename"]
        values = {
            "Reference No": analysis.get("reference_number"),
            "Document Type": analysis.get("document_type"),
            "Department": analysis.get("department"),
            "Sender": analysis.get("sender"),
            "Recipient": analysis.get("recipient"),
            "Subject": analysis.get("subject"),
            "Summary": analysis.get("summary"),
            "Priority": analysis.get("priority", "Normal"),
            "Status": "Received",
            "Current Desk": analysis.get("recommended_desk") or "Receipt / Diary",
            "Received Date": analysis.get("received_date"),
            "Due Date": analysis.get("due_date"),
            "Confidence": analysis.get("confidence"),
            "Language": analysis.get("language"),
            "File Hash": file_info.get("sha256"),
            "Stored Filename": file_info.get("stored_filename"),
            "Original Filename": file_info.get("original_filename"),
            "Read Method": file_info.get("read_method"),
            "Page Count": file_info.get("page_count"),
            "Required Action": analysis.get("required_action"),
            "Sensitive Data": analysis.get("sensitive_data_detected"),
            "Risk Flags": "; ".join(analysis.get("risk_flags", [])),
        }
        children = self._paragraph_blocks(analysis.get("draft_note", ""), "Draft file note", 10000)
        page = self._create_page("documents", title, values, children)
        self.append_text(page["id"], extracted_text, "Extracted document text")
        return page

    def create_run_log(self, action, status, confidence=None, error="", duration_ms=None, document_page_id=""):
        if self.config.AUTO_BOOTSTRAP_NOTION:
            self.ensure_schema("runlogs", RUNLOG_SCHEMA)
        title = f"{action} — {_now_iso()}"
        return self._create_page("runlogs", title, {
            "Action": action, "Status": status, "Confidence": confidence,
            "Duration (ms)": duration_ms, "Error": error,
            "Document Page ID": document_page_id, "Timestamp": _now_iso(),
        })

    def create_approval(self, document_page_id, action, target_desk="", target_status="", note="", reason="", payload=None):
        if self.config.AUTO_BOOTSTRAP_NOTION:
            self.ensure_schema("approvals", APPROVAL_SCHEMA)
        title = f"{action.replace('_', ' ').title()} — {document_page_id[:8]}"
        page = self._create_page("approvals", title, {
            "Document Page ID": document_page_id,
            "Action": action,
            "Status": "Pending",
            "Target Desk": target_desk,
            "Target Status": target_status,
            "Note": note,
            "Reason": reason,
            "Payload": json.dumps(payload or {}, ensure_ascii=False),
            "Created At": _now_iso(),
        })
        self.update_document(document_page_id, {"Status": "Pending Approval"})
        return page

    def update_page(self, page_id, kind, values):
        return self._request("PATCH", f"/pages/{page_id}", json={"properties": self._properties(kind, values, title=self.page_title(self.get_page(page_id)))})

    def update_document(self, page_id, values):
        schema = self.schema("documents")
        props = {}
        for logical_name, value in values.items():
            name = self.resolve_property("documents", logical_name)
            if name in schema and name != self.title_property("documents"):
                typed = self._typed_property(schema[name].get("type"), value)
                if typed is not None:
                    props[name] = typed
        return self._request("PATCH", f"/pages/{page_id}", json={"properties": props})

    def get_page(self, page_id):
        return self._request("GET", f"/pages/{page_id}")

    def page_title(self, page):
        for prop in page.get("properties", {}).values():
            if prop.get("type") == "title":
                return _plain_text(prop.get("title"))
        return "Untitled"

    def page_to_dict(self, page, kind=None):
        result = {"id": page.get("id"), "url": page.get("url"), "title": self.page_title(page), "created_time": page.get("created_time"), "last_edited_time": page.get("last_edited_time")}
        for name, prop in page.get("properties", {}).items():
            kind = prop.get("type")
            if kind == "title": value = _plain_text(prop.get("title"))
            elif kind == "rich_text": value = _plain_text(prop.get("rich_text"))
            elif kind == "select": value = (prop.get("select") or {}).get("name")
            elif kind == "status": value = (prop.get("status") or {}).get("name")
            elif kind == "date": value = (prop.get("date") or {}).get("start")
            elif kind == "number": value = prop.get("number")
            elif kind == "checkbox": value = prop.get("checkbox")
            elif kind == "url": value = prop.get("url")
            else: continue
            result[name] = value
        if kind:
            desired_map = {"documents": DOCUMENT_SCHEMA, "runlogs": RUNLOG_SCHEMA, "approvals": APPROVAL_SCHEMA}
            for logical_name in desired_map.get(kind, {}):
                alias = self.resolve_property(kind, logical_name)
                if logical_name not in result and alias in result:
                    result[logical_name] = result[alias]
        return result

    def query(self, kind, page_size=100):
        payload = {"page_size": min(max(int(page_size), 1), 100), "sorts": [{"timestamp": "created_time", "direction": "descending"}], "result_type": "page"}
        data = self._request("POST", f"/data_sources/{self.data_source_id(kind)}/query", json=payload)
        return [self.page_to_dict(page, kind) for page in data.get("results", []) if page.get("object") == "page"]

    def find_document_by_hash(self, sha256):
        schema = self.schema("documents")
        hash_property = self.resolve_property("documents", "File Hash")
        if hash_property not in schema or not sha256:
            return None
        payload = {
            "page_size": 1,
            "result_type": "page",
            "filter": {"property": hash_property, "rich_text": {"equals": sha256}},
        }
        data = self._request("POST", f"/data_sources/{self.data_source_id('documents')}/query", json=payload)
        pages = [page for page in data.get("results", []) if page.get("object") == "page"]
        return self.page_to_dict(pages[0], "documents") if pages else None

    def search_documents(self, query):
        docs = self.query("documents", 100)
        stop = {"the", "a", "an", "all", "file", "files", "document", "documents", "from", "to", "at", "in", "of", "for", "show", "bring", "find", "get", "me", "please", "currently"}
        words = [w for w in re.findall(r"[\w/-]+", str(query).lower()) if len(w) > 1 and w not in stop]
        if not words:
            return docs
        scored = []
        threshold = len(words) if len(words) <= 2 else math.ceil(len(words) / 2)
        for doc in docs:
            haystack = json.dumps(doc, ensure_ascii=False).lower()
            score = sum(1 for word in words if word in haystack)
            if score >= threshold:
                scored.append((score, doc))
        scored.sort(key=lambda item: (item[0], item[1].get("last_edited_time") or ""), reverse=True)
        return [doc for _, doc in scored]

    def get_page_text(self, page_id):
        output = []
        cursor = None
        while True:
            path = f"/blocks/{page_id}/children?page_size=100"
            if cursor:
                path += f"&start_cursor={cursor}"
            data = self._request("GET", path)
            for block in data.get("results", []):
                kind = block.get("type")
                body = block.get(kind, {})
                rich = body.get("rich_text", [])
                text = _plain_text(rich)
                if text:
                    output.append(text)
            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")
        return "\n".join(output)

    def get_approval(self, page_id):
        return self.page_to_dict(self.get_page(page_id), "approvals")

    def decide_approval(self, approval_id, decision, decision_note=""):
        approval = self.get_approval(approval_id)
        if approval.get("Status") != "Pending":
            raise NotionError("This approval has already been decided")
        approved = decision.lower() == "approve"
        document_id = approval.get("Document Page ID")
        if approved:
            action = approval.get("Action")
            if action == "route_document":
                self.update_document(document_id, {"Current Desk": approval.get("Target Desk"), "Status": "Forwarded"})
            elif action == "change_status":
                self.update_document(document_id, {"Status": approval.get("Target Status")})
            elif action == "add_note":
                self.append_text(document_id, approval.get("Note", ""), "Approved note")
                self.update_document(document_id, {"Status": "Under Review"})
            else:
                raise NotionError(f"Unsupported approval action: {action}")
        else:
            self.update_document(document_id, {"Status": "Under Review"})

        schema = self.schema("approvals")
        values = {"Status": "Approved" if approved else "Rejected", "Decided At": _now_iso(), "Decision Note": decision_note}
        props = {}
        for logical_name, value in values.items():
            name = self.resolve_property("approvals", logical_name)
            if name in schema and name != self.title_property("approvals"):
                props[name] = self._typed_property(schema[name].get("type"), value)
        self._request("PATCH", f"/pages/{approval_id}", json={"properties": props})
        return {"approval_id": approval_id, "decision": "Approved" if approved else "Rejected", "document_page_id": document_id}


_store = None

def init_notion(config):
    global _store
    _store = NotionStore(config)
    return _store

def get_store():
    if _store is None:
        raise RuntimeError("Notion store has not been initialized")
    return _store

def create_document_entry(analysis, file_info=None, extracted_text=""):
    return get_store().create_document(analysis, file_info or {}, extracted_text).get("id")
def create_run_log(action, status, confidence=None, error="", duration_ms=None, document_page_id=""):
    return get_store().create_run_log(action, status, confidence, error, duration_ms, document_page_id)
