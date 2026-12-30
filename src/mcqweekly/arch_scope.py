"""Conservative scope classification from verified measurement paths and commit files."""
from qmetrics.metrics import prefix_of


def _path(value):
    return (isinstance(value, str) and bool(value) and not value.startswith('/')
            and all(part not in ('', '.', '..') for part in value.split('/'))
            and '\\' not in value and '\x00' not in value)


def classify(files, points, complete):
    prefixes = []
    for point in points:
        src = point.get('src')
        if not isinstance(src, str) or (src not in ('', '.') and not _path(src.strip('/'))):
            complete = False
        else:
            prefixes.append(prefix_of(src))
    if not points:
        complete = False
    if not isinstance(files, list):
        return 'unknown'
    if len(files) >= 300:
        complete = False
    for item in files:
        if not isinstance(item, dict):
            complete = False
            continue
        status = item.get('status')
        if status not in ('added', 'removed', 'modified', 'renamed', 'copied', 'changed', 'unchanged'):
            complete = False
        paths = [item.get('filename')]
        if status == 'renamed':
            paths.append(item.get('previous_filename'))
        for path in paths:
            if not _path(path):
                complete = False
            elif path.endswith('.py') and any(path.startswith(prefix) for prefix in prefixes):
                return 'in'
    return 'out' if complete else 'unknown'
