"""Vercel entry point.

vercel.json rewrites every request to /api/index?__p=/<original path>. The function itself only sees
/api/index, so this restores the original path (and query string) before Flask routes the request.
"""
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import app  # noqa: E402

_inner = app.wsgi_app


def _restore_path(environ, start_response):
    pairs = parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    orig = [v for k, v in pairs if k == "__p"]
    if orig:
        environ["PATH_INFO"] = orig[-1] or "/"
        environ["QUERY_STRING"] = urlencode([(k, v) for k, v in pairs if k != "__p"])
    return _inner(environ, start_response)


app.wsgi_app = _restore_path
