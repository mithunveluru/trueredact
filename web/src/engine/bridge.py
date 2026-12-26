# Runs inside the worker. Turns Session calls into plain strings and bytes.
import json

from trueredact.session import EngineError, Session

_open = {}


def _close():
    for session in _open.values():
        session.close()
    _open.clear()


def open_file(data, max_pages, max_bytes):
    _close()
    try:
        _open["original"] = Session(
            data.to_bytes(), max_pages=max_pages, max_bytes=max_bytes
        )
    except EngineError as exc:
        return json.dumps({"problem": exc.code})
    return json.dumps(_open["original"].info())


def scan_page(page):
    return json.dumps(_open["original"].scan_page(page))


def result():
    return json.dumps(_open["original"].result())


def render(page, width, copy):
    """None for a page that is too heavy to be drawn."""
    return _open[copy].render(page, width)


def fix(include, max_pages, max_bytes, progress):
    report = _open["original"].fix(json.loads(include), progress)
    data = report.pop("data")
    if data is not None:
        _open["fixed"] = Session(data, max_pages=max_pages, max_bytes=max_bytes)
    return json.dumps(report), data


def close_file():
    _close()
