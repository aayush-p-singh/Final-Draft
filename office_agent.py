from ai_analyzer import summarize_text, understand_agent_command


class OfficeAgent:
    READ_ONLY_ACTIONS = {"list_documents", "search_documents", "read_document", "list_approvals"}
    WRITE_ACTIONS = {"route_document", "add_note", "change_status"}

    def __init__(self, store, config):
        self.store = store
        self.config = config

    def _resolve_document(self, command):
        page_id = command.get("document_page_id", "").strip()
        if page_id:
            return self.store.page_to_dict(self.store.get_page(page_id), "documents")
        query = command.get("query", "").strip()
        matches = self.store.search_documents(query)
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise ValueError("No matching document was found. Include its title, reference number, or Notion page ID.")
        raise ValueError(f"More than one document matched. Provide a page ID. Matches: {[d['title'] for d in matches[:10]]}")

    def handle(self, message):
        command = understand_agent_command(message, self.config.SARVAM_API_KEY, self.config.SARVAM_MODEL)
        action = command["action"]

        if action == "list_documents":
            query = command.get("query", "").strip()
            documents = self.store.search_documents(query) if query else self.store.query("documents", 50)
            return {"mode": "read", "command": command, "documents": documents, "count": len(documents)}
        if action == "search_documents":
            documents = self.store.search_documents(command.get("query", ""))
            return {"mode": "read", "command": command, "documents": documents, "count": len(documents)}
        if action == "list_approvals":
            approvals = self.store.query("approvals", 50)
            return {"mode": "read", "command": command, "approvals": approvals, "count": len(approvals)}
        if action == "read_document":
            document = self._resolve_document(command)
            text = self.store.get_page_text(document["id"])
            answer = summarize_text(
                text, command.get("reason") or command.get("query") or message,
                self.config.SARVAM_API_KEY, self.config.SARVAM_MODEL,
            )
            return {"mode": "read", "command": command, "document": document, "answer": answer}
        if action in self.WRITE_ACTIONS:
            document = self._resolve_document(command)
            approval = self.store.create_approval(
                document_page_id=document["id"], action=action,
                target_desk=command.get("target_desk", ""),
                target_status=command.get("status", ""),
                note=command.get("note", ""), reason=command.get("reason", ""),
                payload=command,
            )
            return {
                "mode": "approval_required", "command": command,
                "document": document, "approval_page_id": approval["id"],
                "message": "The action was proposed and is waiting for human approval."
            }
        return {"mode": "unknown", "command": command, "message": "I could not determine a safe office-file action from that instruction."}
