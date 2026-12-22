"""Last valid source responses, kept across proxy container recreations."""
import logging
import os
import tempfile


def read_source(name):
    filename = os.path.join(os.environ.get('SOURCE_CACHE_DIR', '/app/source-cache'), name)
    try:
        with open(filename, encoding='utf-8') as handle:
            body = handle.read()
        logging.warning('[SourceCache]: Using previous %s response (saved at %s)',
                        name, os.path.getmtime(filename))
        return body
    except FileNotFoundError:
        return None


def save_source(name, body):
    directory = os.environ.get('SOURCE_CACHE_DIR', '/app/source-cache')
    temporary = None
    try:
        os.makedirs(directory, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as handle:
            temporary = handle.name
            handle.write(body)
        os.replace(temporary, os.path.join(directory, name))
    except OSError:
        logging.exception('[SourceCache]: Cannot persist %s', name)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
