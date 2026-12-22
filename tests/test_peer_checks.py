"""Exercise the probe methods with a synthetic AceClient, without an engine."""
import ast
import logging
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class PeerChecksTests(unittest.TestCase):
    def probe(self, statuses):
        now = [1000.0]
        client = types.SimpleNamespace(_response={}, _write=lambda value: None,
                                      GetAUTH=lambda: None,
                                      GetLOADASYNC=lambda params: {'status': 1},
                                      StopBroadcast=lambda: None, ShutdownAce=lambda: None)
        def get_status():
            now[0] += 1
            return statuses.pop(0) if len(statuses) > 1 else statuses[0]
        client.GetSTATUS = get_status
        aceclient = types.ModuleType('aceclient')
        aceclient.AceClient = lambda params: client
        messages = types.ModuleType('aceclient.acemessages')
        messages.AceConst = types.SimpleNamespace(START_PARAMS=[])
        messages.AceRequest = types.SimpleNamespace(START=lambda params: params)
        aceclient.acemessages = messages
        def sleep(seconds):
            now[0] += seconds
        namespace = {'time': types.SimpleNamespace(time=lambda: now[0]),
                     'gevent': types.SimpleNamespace(sleep=sleep, event=types.SimpleNamespace(AsyncResult=lambda: None))}
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'plugins/statplugin_plugin.py').read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        methods = [node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name in ('_check_with_peers', 'check_channel_peers')]
        exec(compile(ast.Module(body=methods, type_ignores=[]), '<probe-methods>', 'exec'), namespace)
        config = types.SimpleNamespace(ace={}, acekey='', acesex='', aceage='', aceconntimeout=5,
                                       aceresulttimeout=5, acestreamtype={})
        probe = types.SimpleNamespace(AceConfig=config, logger=logging.getLogger(__name__), channel_status_cache={})
        probe._check_with_peers = types.MethodType(namespace['_check_with_peers'], probe)
        probe.check_channel_peers = types.MethodType(namespace['check_channel_peers'], probe)
        with patch.dict(sys.modules, {'aceclient': aceclient, 'aceclient.acemessages': messages}):
            result = probe.check_channel_peers('a' * 40, 15)
            cached = probe.check_channel_peers('a' * 40, 15)
        return result, cached, now[0] - 1000

    def test_waits_beyond_first_peer_and_caches_observation(self):
        result, cached, elapsed = self.probe([{'status': 'prebuf', 'peers': 1}, {'status': 'dl', 'peers': 3}])
        self.assertEqual(result['total_peers'], 3)
        self.assertTrue(result['status_collected'])
        self.assertTrue(cached['status_collected'])
        self.assertGreater(elapsed, 2)

    def test_zero_peers_uses_full_window(self):
        result, _, elapsed = self.probe([{'status': 'idle', 'peers': 0}])
        self.assertEqual(result['total_peers'], 0)
        self.assertTrue(result['status_collected'])
        self.assertGreaterEqual(elapsed, 15)

    def test_missing_status_is_not_a_zero_peer_measurement(self):
        result, cached, _ = self.probe([{'status': 'error'}])
        self.assertFalse(result['status_collected'])
        self.assertFalse(cached['status_collected'])


if __name__ == '__main__':
    unittest.main()
