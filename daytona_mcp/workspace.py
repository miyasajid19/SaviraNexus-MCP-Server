from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath
from typing import Any


_SECRET_NAMES = {".netrc", ".ssh", "id_rsa", "id_ed25519", "credentials", "credentials.json"}
_MAX_READ_BYTES = 2_000_000


def _safe_relative(path: str) -> str:
    if "\x00" in path or "\\" in path:
        raise ValueError("Use a relative POSIX path inside the opened project.")
    candidate = PurePosixPath(path or ".")
    if candidate.is_absolute() or any(part in {"..", "."} for part in candidate.parts if part != "."):
        raise ValueError("Path must stay inside the opened project workspace.")
    if any(part.casefold() in _SECRET_NAMES or part.casefold().startswith(".env")
           or part.casefold().endswith(".pem") for part in candidate.parts):
        raise PermissionError("Secret/config credential files are blocked by this server.")
    return "" if str(candidate) == "." else str(candidate)


def _join(root: str, relative: str) -> str:
    safe = _safe_relative(relative)
    return root.rstrip("/") + (f"/{safe}" if safe else "")


class SandboxWorkspace:
    """File operations rooted at one Daytona project directory."""

    def __init__(self, sandbox: Any, root: str):
        self.sandbox = sandbox
        self.root = root.rstrip("/")

    def validate_path(self, path: str) -> str:
        return _join(self.root, path)

    async def list_directory(self, path: str = ".") -> list[dict[str, Any]]:
        result = await self.sandbox.fs.list_files(_join(self.root, path))
        return [item.model_dump() if hasattr(item, "model_dump") else dict(item) for item in result]

    async def get_file_info(self, path: str) -> dict[str, Any]:
        target = _join(self.root, path)
        info = await self.sandbox.fs.get_file_info(target)
        return info.model_dump() if hasattr(info, "model_dump") else dict(info)

    async def delete_file(self, path: str, recursive: bool = False) -> dict[str, Any]:
        if not path or path == ".":
            raise ValueError("The project workspace root cannot be deleted.")
        target = _join(self.root, path)
        info = await self.sandbox.fs.get_file_info(target)
        if info.is_dir and not recursive:
            raise ValueError("Path is a directory; set recursive=true to remove it and its contents.")
        await self.sandbox.fs.delete_file(target, recursive=recursive)
        return {"path": path, "deleted": True}

    async def _ensure_directory(self, relative: str) -> str:
        safe = _safe_relative(relative)
        current = self.root
        for component in PurePosixPath(safe).parts:
            current = f"{current}/{component}"
            # Daytona list_files returns direct children with their absolute paths.
            parent = current.rsplit("/", 1)[0]
            entries = await self.sandbox.fs.list_files(parent)
            found = any(getattr(entry, "path", "").rstrip("/") == current.rstrip("/") for entry in entries)
            if not found:
                await self.sandbox.fs.create_folder(current, "755")
        return current

    async def read_file(self, path: str, start_line: int | None = None,
                        end_line: int | None = None, max_bytes: int = _MAX_READ_BYTES) -> dict[str, Any]:
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or not 1 <= max_bytes <= _MAX_READ_BYTES:
            raise ValueError(f"max_bytes must be between 1 and {_MAX_READ_BYTES}.")
        target = _join(self.root, path)
        info = await self.sandbox.fs.get_file_info(target)
        size = getattr(info, "size", None)
        if size is not None and size > min(max_bytes, _MAX_READ_BYTES):
            raise ValueError(f"File is {size} bytes; read limit is {min(max_bytes, _MAX_READ_BYTES)}.")
        content = await self.sandbox.fs.download_file(target)
        if len(content) > max_bytes:
            raise ValueError(f"File is {len(content)} bytes; read limit is {max_bytes}.")
        text = content.decode("utf-8")
        if start_line is not None or end_line is not None:
            lines = text.splitlines()
            start = 1 if start_line is None else start_line
            end = len(lines) if end_line is None else end_line
            if start < 1 or end < start:
                raise ValueError("Line numbers are 1-based and end_line must be >= start_line.")
            text = "\n".join(lines[start - 1:end])
        return {"path": path, "content": text, "bytes": len(content)}

    async def write_file(self, path: str, content: str, mode: str = "overwrite") -> dict[str, Any]:
        if mode not in {"overwrite", "append"}:
            raise ValueError("mode must be overwrite or append")
        target = _join(self.root, path)
        data = content.encode("utf-8")
        if mode == "append":
            parent = str(PurePosixPath(target).parent)
            entries = await self.sandbox.fs.list_files(parent)
            exists = any(str(getattr(entry, "path", "")).rstrip("/") == target for entry in entries)
            if exists:
                data = await self.sandbox.fs.download_file(target) + data
        parent = str(PurePosixPath(path).parent)
        if parent != ".":
            await self._ensure_directory(parent)
        await self.sandbox.fs.upload_file(data, target)
        return {"path": path, "bytes_written": len(content.encode("utf-8")), "mode": mode}

    async def create_directory(self, path: str) -> dict[str, Any]:
        target = await self._ensure_directory(path)
        return {"path": path, "created": True}

    async def replace_text(self, path: str, old_text: str, new_text: str,
                           replace_all: bool = False) -> dict[str, Any]:
        if not old_text:
            raise ValueError("old_text must not be empty")
        item = await self.read_file(path)
        count = item["content"].count(old_text)
        if not count:
            return {"path": path, "replacements": 0, "changed": False}
        if count > 1 and not replace_all:
            raise ValueError(f"Found {count} matches; set replace_all=true or use a more specific text block.")
        updated = item["content"].replace(old_text, new_text, -1 if replace_all else 1)
        await self.write_file(path, updated)
        return {"path": path, "replacements": count if replace_all else 1, "changed": True}

    async def edit_file_lines(self, path: str, start_line: int, end_line: int,
                              replacement: str) -> dict[str, Any]:
        if start_line < 1 or end_line < start_line:
            raise ValueError("Use 1-based start_line and end_line >= start_line.")
        item = await self.read_file(path)
        lines = item["content"].splitlines()
        if start_line > len(lines) + 1 or end_line > len(lines):
            raise ValueError(f"Requested range is outside the file ({len(lines)} lines).")
        inserted = replacement.splitlines()
        updated = lines[:start_line - 1] + inserted + lines[end_line:]
        await self.write_file(path, "\n".join(updated) + ("\n" if item["content"].endswith("\n") else ""))
        return {"path": path, "removed_lines": end_line - start_line + 1,
                "inserted_lines": len(inserted)}

    async def search_files(self, pattern: str, content_pattern: str | None = None,
                           max_results: int = 100) -> list[dict[str, Any]]:
        if max_results < 1 or max_results > 500:
            raise ValueError("max_results must be between 1 and 500")
        compiled = None
        if content_pattern is not None:
            if len(content_pattern) > 500:
                raise ValueError("content_pattern must not exceed 500 characters")
            compiled = re.compile(content_pattern, re.IGNORECASE | re.MULTILINE)
        entries = await self.sandbox.fs.list_files(self.root, depth=10)
        out = []
        for entry in entries:
            full_path = str(getattr(entry, "path", ""))
            rel = full_path.removeprefix(self.root.rstrip("/") + "/")
            name = str(getattr(entry, "name", "") or PurePosixPath(full_path).name)
            if not fnmatch.fnmatch(name, pattern) and not fnmatch.fnmatch(rel, pattern):
                continue
            if getattr(entry, "is_dir", False):
                continue
            if content_pattern is not None:
                try:
                    body = (await self.read_file(rel))["content"]
                except (UnicodeDecodeError, ValueError, PermissionError):
                    continue
                if compiled.search(body) is None:
                    continue
            out.append({"path": rel, "name": name})
            if len(out) >= max_results:
                break
        return out

