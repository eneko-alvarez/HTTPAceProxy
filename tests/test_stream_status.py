"""Passive stats must retain protocol parsing and never start another session."""
import ast
from pathlib import Path
import time
import types
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]


def method(path, name, namespace):
    tree = ast.parse(path.read_text())
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and any(isinstance(item, ast.FunctionDef) and item.name == name for item in node.body))
    node = next(item for item in cls.body if isinstance(item, ast.FunctionDef) and item.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), namespace)
    return namespace[name]


class StreamStatusTests(unittest.TestCase):
    def test_status_keeps_legacy_fields_and_saves_buffer_and_observation(self):
        fields = ('status', 'total_progress', 'immediate_progress', 'speed_down', 'http_speed_down', 'speed_up', 'peers', 'http_peers', 'downloaded', 'http_downloaded', 'uploaded')
        parse = method(ROOT / 'aceclient/aceclient.py', '_status_', {'AceConst': types.SimpleNamespace(STATUS=fields)})
        client = types.SimpleNamespace()
        data = parse(client, ['STATUS', 'main:prebuf;12;2;0;5;100;20;0;7;2;10000;500;0'])
        self.assertEqual(data['peers'], '7')
        self.assertEqual(data['downloaded'], '10000')
        self.assertEqual(data['speed_down'], '100')
        self.assertNotIn('buffer_progress', data)
        self.assertEqual(client.last_status['buffer_progress'], '12')
        self.assertLess(abs(client.last_status['observed_at'] - time.time()), 2)

    def test_only_matching_fresh_observations_are_returned(self):
        read = method(ROOT / 'plugins/statplugin_plugin.py', 'stream_status', {'time': time})
        cid = 'a' * 40
        fresh = types.SimpleNamespace(content_id=cid, ace=types.SimpleNamespace(last_status={'observed_at': time.time(), 'peers': '2'}))
        stale = types.SimpleNamespace(content_id=cid, ace=types.SimpleNamespace(last_status={'observed_at': time.time() - 10, 'peers': '9'}))
        other = types.SimpleNamespace(content_id='b' * 40, ace=types.SimpleNamespace(last_status={'observed_at': time.time(), 'peers': '7'}))
        service = types.SimpleNamespace(AceConfig=types.SimpleNamespace(ace={'aceHostIP':'engine','aceHTTPport':6878}), AceProxy=types.SimpleNamespace(clientcounter=types.SimpleNamespace(getAllClientsList=lambda: [fresh, stale, other])))
        response = Mock(status_code=200)
        response.json.return_value = {'result': {'version': '3.2'}}
        with patch('requests.get', return_value=response):
            result = read(service, cid)
        self.assertTrue(result['engine_available'])
        self.assertEqual(len(result['samples']), 1)
        self.assertEqual(result['samples'][0]['peers'], '2')
        with patch('requests.get', side_effect=OSError('offline')):
            self.assertFalse(read(service, cid)['engine_available'])


if __name__ == '__main__':
    unittest.main()
