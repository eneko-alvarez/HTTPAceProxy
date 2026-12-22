"""Metadata sockets must be isolated from other viewers and always released."""
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

from test_stream_status import method

ROOT = Path(__file__).resolve().parents[1]


class MetadataConnectionTests(unittest.TestCase):
    def test_overlapping_requests_do_not_close_each_others_socket(self):
        first, second = Mock(), Mock()
        second.GetCONTENTINFO.return_value = {'infohash': 'second'}
        factory = Mock(side_effect=[first, second])
        resolve = method(ROOT / 'acehttp.py', 'getContentInfo', {
            'aceclient': types.SimpleNamespace(AceClient=factory)
        })

        def overlapping(_):
            self.assertEqual(resolve(types.SimpleNamespace()), {'infohash': 'second'})
            second._read.kill.assert_called_once()
            first._read.kill.assert_not_called()
            return {'infohash': 'first'}

        first.GetCONTENTINFO.side_effect = overlapping
        self.assertEqual(resolve(types.SimpleNamespace()), {'infohash': 'first'})
        first._read.kill.assert_called_once()

    def test_authentication_or_load_failure_releases_own_socket(self):
        for stage in ('GetAUTH', 'GetCONTENTINFO'):
            with self.subTest(stage=stage):
                client = Mock()
                getattr(client, stage).side_effect = RuntimeError('engine timeout')
                resolve = method(ROOT / 'acehttp.py', 'getContentInfo', {
                    'aceclient': types.SimpleNamespace(AceClient=lambda _: client)
                })
                with self.assertRaises(RuntimeError):
                    resolve(types.SimpleNamespace())
                client._read.kill.assert_called_once()


if __name__ == '__main__':
    unittest.main()
