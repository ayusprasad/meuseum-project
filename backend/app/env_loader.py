"""Read backend environment files without exposing their values to logs or clients."""
import os
import re
from pathlib import Path


OPENAI_SETTINGS = frozenset({
    'OPENAI_API_KEY', 'OPENAI_WEB_MODEL', 'OPENAI_WEB_TIMEOUT_S',
    'WEB_SEARCH_PROVIDER', 'ENABLE_WEB_FALLBACK',
})


def load_environment(root: Path, environ=None):
    """Process environment > nonempty openai.local.env settings > ordinary .env.

    A blank local key does not shadow an existing key in .env. The dedicated
    file accepts only web-search settings, never LLM URLs or frontend settings.
    UTF-8 BOM, CRLF, quoted values and trailing comments work in Windows editors.
    """
    target = os.environ if environ is None else environ
    for filename, allowed in (('openai.local.env', OPENAI_SETTINGS), ('.env', None)):
        path = root / filename
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            match = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$', line)
            if not match:
                continue
            key, value = match.groups()
            if allowed is not None and key not in allowed:
                continue
            value = value.strip()
            if value.startswith('#'):
                value = ''
            elif value.startswith(('"', "'")):
                end = value.find(value[0], 1)
                if end < 0 or (value[end + 1:].strip() and not value[end + 1:].lstrip().startswith('#')):
                    continue
                value = value[1:end]
            else:
                value = re.split(r'\s+#', value, maxsplit=1)[0].strip()
            if allowed is not None:
                value = value.strip()
                if not value:
                    continue
            target.setdefault(key, value)
