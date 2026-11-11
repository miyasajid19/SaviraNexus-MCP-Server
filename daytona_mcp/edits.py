from __future__ import annotations

import difflib
import secrets
import time
from dataclasses import dataclass

from .workspace import SandboxWorkspace

_MAX_FILE_BYTES = 2_000_000
_MAX_CHANGE_SET_BYTES = 8_000_000


@dataclass
class Change:
    change_id: str
    session: str
    path: str
    before: str | None
    after: str | None
    operation: str
    diff: str
    change_set_id: str | None = None
    status: str = "pending"
    applied_content: str | None = None
    created_at: float = 0.0


class FileEditStore:
    """Workspace-session scoped proposals with guarded accept/revert operations."""

    def __init__(self):
        self.changes: dict[str, Change] = {}
        self.change_sets: dict[str, list[str]] = {}

    async def propose_one(self, session: str, workspace: SandboxWorkspace,
                          path: str, after: str) -> dict:
        if len(after.encode("utf-8")) > _MAX_FILE_BYTES:
            raise ValueError(f"Proposed file content exceeds {_MAX_FILE_BYTES} bytes.")
        before = (await workspace.read_file(path))["content"]
        if before == after:
            raise ValueError("The proposed content is identical to the current file.")
        return self._store(session, [(path, before, after, "modify")], single=True)

    async def propose_many(self, session: str, workspace: SandboxWorkspace,
                           changes: list[dict]) -> dict:
        if not changes or len(changes) > 100:
            raise ValueError("changes must contain between 1 and 100 file operations")
        prepared, seen, total_bytes = [], set(), 0
        for item in changes:
            if not isinstance(item, dict):
                raise TypeError("Each change must be an object")
            op, path = item.get("operation", "modify"), item.get("path")
            if op not in {"create", "modify", "delete"} or not isinstance(path, str) or not path.strip():
                raise ValueError("Each change needs a relative path and create, modify, or delete operation")
            workspace.validate_path(path)
            key = path.casefold()
            if key in seen:
                raise ValueError(f"Duplicate path in change set: {path}")
            seen.add(key)
            if op == "create":
                try:
                    await workspace.get_file_info(path)
                except Exception as exc:
                    if getattr(exc, "status_code", None) != 404 and not isinstance(exc, FileNotFoundError):
                        raise
                    before, after = None, item.get("content")
                else:
                    raise FileExistsError(f"Cannot create; file already exists: {path}")
            else:
                before = (await workspace.read_file(path))["content"]
                after = None if op == "delete" else item.get("content")
            if op != "delete" and not isinstance(after, str):
                raise ValueError(f"{op} requires string content: {path}")
            before_bytes = len(before.encode("utf-8")) if before is not None else 0
            after_bytes = len(after.encode("utf-8")) if after is not None else 0
            if before_bytes > _MAX_FILE_BYTES or after_bytes > _MAX_FILE_BYTES:
                raise ValueError(f"File content for {path} exceeds {_MAX_FILE_BYTES} bytes.")
            total_bytes += before_bytes + after_bytes
            if total_bytes > _MAX_CHANGE_SET_BYTES:
                raise ValueError(f"Total before/after content exceeds {_MAX_CHANGE_SET_BYTES} bytes.")
            if op == "modify" and before == after:
                raise ValueError(f"Proposed content is identical to current file: {path}")
            prepared.append((path, before, after, op))
        return self._store(session, prepared)

    def _store(self, session: str, prepared: list[tuple[str, str | None, str | None, str]],
               single: bool = False) -> dict:
        change_set_id = None if single else secrets.token_urlsafe(24)
        ids = []
        for path, before, after, op in prepared:
            diff = "".join(difflib.unified_diff(
                (before or "").splitlines(keepends=True), (after or "").splitlines(keepends=True),
                fromfile=f"a/{path}" if before is not None else "/dev/null",
                tofile=f"b/{path}" if after is not None else "/dev/null", n=3))
            cid = secrets.token_urlsafe(24)
            self.changes[cid] = Change(cid, session, path, before, after, op, diff,
                                       change_set_id, created_at=time.monotonic())
            ids.append(cid)
        if change_set_id:
            self.change_sets[change_set_id] = ids
            return self._view_set(change_set_id)
        return self._view(self.changes[ids[0]])

    async def accept(self, session: str, workspace: SandboxWorkspace, change_id: str) -> dict:
        item = self._get(session, change_id)
        if item.status != "pending":
            raise ValueError(f"This change is already {item.status}")
        try:
            current = (await workspace.read_file(item.path))["content"]
            exists = True
        except Exception as exc:
            if getattr(exc, "status_code", None) != 404 and not isinstance(exc, FileNotFoundError):
                raise
            current, exists = None, False
        if item.operation == "create":
            if exists:
                item.status = "stale"
                raise ValueError("Cannot accept: a file now exists at this path.")
            await workspace.write_file(item.path, item.after or "")
        else:
            if not exists or current != item.before:
                item.status = "stale"
                raise ValueError("Cannot accept: file changed after this proposal was created.")
            if item.operation == "delete":
                await workspace.delete_file(item.path)
            else:
                await workspace.write_file(item.path, item.after or "")
        item.applied_content = item.after
        item.status = "accepted"
        return self._view(item)

    def reject(self, session: str, change_id: str) -> dict:
        item = self._get(session, change_id)
        if item.status == "pending":
            item.status = "rejected"
        elif item.status != "rejected":
            raise ValueError(f"This change is already {item.status}")
        return self._view(item)

    async def revert(self, session: str, workspace: SandboxWorkspace, change_id: str) -> dict:
        item = self._get(session, change_id)
        if item.status != "accepted":
            raise ValueError("Only an applied change can be reverted")
        try:
            current = (await workspace.read_file(item.path))["content"]
            exists = True
        except Exception as exc:
            if getattr(exc, "status_code", None) != 404 and not isinstance(exc, FileNotFoundError):
                raise
            current, exists = None, False
        if item.operation == "delete":
            if exists:
                raise ValueError("Cannot revert safely: a file now exists at this path.")
            await workspace.write_file(item.path, item.before or "")
        elif not exists or current != item.applied_content:
            raise ValueError("Cannot revert safely: file changed since this proposal was applied.")
        elif item.operation == "create":
            await workspace.delete_file(item.path)
        else:
            await workspace.write_file(item.path, item.before or "")
        item.status = "reverted"
        return self._view(item)

    async def resolve_all(self, session: str, workspace: SandboxWorkspace,
                          change_set_id: str, accept: bool) -> dict:
        results = []
        for cid in self._set_ids(session, change_set_id):
            try:
                view = (await self.accept(session, workspace, cid) if accept
                        else self.reject(session, cid))
                results.append({"change_id": cid, "status": view["status"], "path": view["path"]})
            except Exception as exc:  # noqa: BLE001 - return per-file outcome for a multi-file operation
                results.append({"change_id": cid, "status": "error", "error": str(exc)})
        return {**self._view_set(change_set_id), "results": results}

    async def revert_all(self, session: str, workspace: SandboxWorkspace,
                         change_set_id: str) -> dict:
        results = []
        for cid in self._set_ids(session, change_set_id):
            item = self._get(session, cid)
            if item.status != "accepted":
                continue
            try:
                view = await self.revert(session, workspace, cid)
                results.append({"change_id": cid, "status": view["status"], "path": view["path"]})
            except Exception as exc:  # noqa: BLE001 - return per-file outcome for a multi-file operation
                results.append({"change_id": cid, "status": "error", "error": str(exc)})
        return {**self._view_set(change_set_id), "results": results, "mode": "undo"}

    def get(self, session: str, change_id: str) -> dict:
        return self._view(self._get(session, change_id))

    def get_set(self, session: str, change_set_id: str) -> dict:
        self._set_ids(session, change_set_id)
        return self._view_set(change_set_id)

    def _get(self, session: str, change_id: str) -> Change:
        item = self.changes.get(change_id)
        if not item or item.session != session:
            raise ValueError("Unknown, expired, or inaccessible change_id")
        return item

    def _set_ids(self, session: str, change_set_id: str) -> list[str]:
        ids = self.change_sets.get(change_set_id)
        if not ids or any(self.changes[cid].session != session for cid in ids):
            raise ValueError("Unknown or inaccessible change_set_id")
        return ids

    def _view_set(self, change_set_id: str) -> dict:
        files = [self._view(self.changes[cid]) for cid in self.change_sets[change_set_id]]
        counts = {state: sum(file["status"] == state for file in files)
                  for state in ("accepted", "rejected", "reverted", "pending", "stale")}
        return {"change_set_id": change_set_id, "status": "pending" if counts["pending"] else "resolved",
                "change_ids": self.change_sets[change_set_id], "files": files,
                "summary": {"total": len(files), **counts}}

    @staticmethod
    def _view(item: Change) -> dict:
        return {"change_id": item.change_id, "path": item.path, "status": item.status,
                "diff": item.diff, "original_content": item.before, "proposed_content": item.after,
                "operation": item.operation, "change_set_id": item.change_set_id,
                "created_at_seconds_ago": round(time.monotonic() - item.created_at, 1)}
