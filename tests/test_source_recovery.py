import glob
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] if '__file__' in globals() and not __file__.startswith('<') else Path('/app')
sys.path[:0] = glob.glob(str(ROOT / 'modules/wheels/*.whl')) + [str(ROOT / 'modules'), str(ROOT / 'plugins')]

import requests
from source_cache import read_source, save_source
from acepl_plugin import Acepl
from newera_plugin import Newera, embedded_playlist
from elcano_plugin import Elcano
from af1c1onados_plugin import Af1c1onados

HASH = 'a' * 40
VALID_ACEPL = json.dumps([{'name': 'Example', 'infohash': HASH, 'categories': ['tv']}])
VALID_M3U = '#EXTM3U\n#EXTINF:-1,Example\nacestream://' + HASH + '\n'


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.env = patch.dict(os.environ, {'SOURCE_CACHE_DIR': self.directory.name})
        self.env.start()
        self.addCleanup(self.env.stop)

    def acepl(self):
        plugin = Acepl.__new__(Acepl)
        plugin.headers = {}
        plugin.playlist = plugin.channels = plugin.picons = plugin.etag = None
        return plugin

    def test_newera_decodes_only_the_named_publishers_download(self):
        from urllib.parse import quote
        page = '<a download="lista_iptv.m3u" href="data:text/plain;charset=utf-8,' + quote(VALID_M3U) + '">download</a>'
        self.assertEqual(embedded_playlist(page), VALID_M3U)
        self.assertIsNone(embedded_playlist(page.replace('lista_iptv.m3u', 'other.m3u')))
        self.assertIsNone(embedded_playlist('<a download="lista_iptv.m3u" href="data:text/plain,error">'))

    def test_acepl_uses_saved_response_on_network_failure(self):
        save_source('acepl.json', VALID_ACEPL)
        plugin = self.acepl()
        with patch('acepl_plugin.requests.get', side_effect=requests.ConnectionError('offline')):
            self.assertTrue(plugin.Playlistparser())
        self.assertEqual(plugin.channels, {'Example': 'infohash://' + HASH})

    def test_acepl_keeps_every_link_that_shares_a_name(self):
        plugin = self.acepl()
        data = [{'name': 'Example', 'infohash': digit * 40} for digit in 'abb']
        with patch.object(plugin, '_source_data', return_value=(data, None)):
            self.assertTrue(plugin.Playlistparser())
        self.assertEqual(plugin.channels, {'Example': 'infohash://' + 'a' * 40, 'Example (2)': 'infohash://' + 'b' * 40})
        exported = plugin.playlist.exportm3u(hostport='proxy:8888', path='/acepl/channel', query='').decode()
        self.assertIn('/acepl/channel/Example%20%282%29.ts', exported)

    def test_acepl_invalid_update_keeps_previous_channels(self):
        plugin = self.acepl()
        with patch.object(plugin, '_source_data', return_value=(json.loads(VALID_ACEPL), VALID_ACEPL)):
            self.assertTrue(plugin.Playlistparser())
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.text = '<html>upstream error</html>'
        with patch('acepl_plugin.requests.get', return_value=response):
            self.assertTrue(plugin.Playlistparser())
        self.assertEqual(plugin.channels, {'Example': 'infohash://' + HASH})
        self.assertEqual(read_source('acepl.json'), VALID_ACEPL)

    def test_acepl_does_not_publish_empty_or_invalid_hash_data(self):
        plugin = self.acepl()
        plugin.channels = {'Previous': 'acestream://' + HASH}
        invalid = [{'name': 'Bad', 'infohash': 'not-a-hash'}]
        with patch.object(plugin, '_source_data', return_value=(invalid, json.dumps(invalid))):
            self.assertFalse(plugin.Playlistparser())
        self.assertIn('Previous', plugin.channels)
        self.assertIsNone(read_source('acepl.json'))

    def test_newera_falls_back_only_to_m3u_and_keeps_original_cache_age(self):
        save_source('newera.m3u', VALID_M3U)
        cache_path = Path(self.directory.name) / 'newera.m3u'
        os.utime(cache_path, (100, 100))
        plugin = Newera.__new__(Newera)
        plugin.playlist = plugin.channels = plugin.picons = plugin.etag = None
        plugin.playlisttime = time.time()
        plugin.headers = {}
        plugin.source_url = None
        with patch.object(plugin, '_download_remote_playlist', side_effect=requests.ConnectionError('offline')):
            self.assertTrue(plugin.Playlistparser())
        self.assertIn('Example', plugin.channels)
        self.assertEqual(cache_path.stat().st_mtime, 100)
        save_source('newera.m3u', '<html>error</html>')
        with patch.object(plugin, '_download_remote_playlist', side_effect=requests.ConnectionError('offline')):
            self.assertFalse(plugin.Playlistparser())
        self.assertIn('Example', plugin.channels)

    def test_elcano_failed_download_is_not_reported_as_304_with_no_playlist(self):
        plugin = Elcano.__new__(Elcano)
        plugin.playlist = plugin.channels = plugin.picons = plugin.etag = None
        plugin.headers = {}
        with patch('elcano_plugin.requests.Session') as session:
            session.return_value.get.side_effect = requests.ConnectionError('offline')
            self.assertFalse(plugin.Playlistparser())

    def test_shortener_uses_publishers_catalog_without_contacting_shortener(self):
        plugin = Af1c1onados.__new__(Af1c1onados)
        plugin.logger = logging.getLogger('test')
        entry = {'path': '09. Movistar.Ellas.w3u', 'url': 'https://raw.githubusercontent.com/af1Series1/Tritolgia/main/09.%20Movistar.Ellas.w3u',
                 'strict': plugin._normalize_catalog_name('09. Movistar.Ellas.w3u'),
                 'compact': plugin._normalize_catalog_name('09. Movistar.Ellas.w3u', compact=True)}
        with patch.object(plugin, '_load_catalog_index', return_value=[entry]), patch('af1c1onados_plugin.requests.get') as get:
            self.assertEqual(plugin._resolve_shortener_url('https://urlfy.org/test', 'M ELLAS #VAMOS'), entry['url'])
            get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
