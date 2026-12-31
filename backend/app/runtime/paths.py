import posixpath

from app.errors import AppError


def safe_relative_path(path: str, *, allow_root: bool = False) -> str:
    """Normalise a workspace path. Rejects absolute paths, traversal and anything inside ``.git``."""
    if not path or "\x00" in path or "\\" in path or len(path) > 500 or path.startswith("/"):
        raise AppError("Path must be relative to the repository root", code="invalid_path")
    clean = posixpath.normpath(path)
    parts = clean.split("/")
    if ".." in parts or any(p.lower() == ".git" for p in parts):
        raise AppError("Path is outside the repository", code="invalid_path")
    if clean == "." and not allow_root:
        raise AppError("Path must name a file", code="invalid_path")
    return clean
