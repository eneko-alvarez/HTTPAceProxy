#-*- coding: utf-8 -*-
'''
AcePL Playlist Plugin
Gets channel list from Acestream API (JSON format)
http://ip:port/acepl
http://ip:port/acepl.m3u8
'''

__author__ = 'jocebal'

import traceback
import re
import gevent, requests, os, time, json
import logging, zlib
from urllib3.packages.six.moves.urllib.parse import urlparse, quote, unquote
from urllib3.packages.six import ensure_str, ensure_text, ensure_binary
from PlaylistGenerator import PlaylistGenerator
from requests_file import FileAdapter
from utils import schedule, query_get
from source_cache import read_source, save_source
import config.acepl as config

class Acepl(object):

    handlers = ('acepl',)

    def __init__(self, AceConfig, AceProxy):
        self.picons = self.channels = self.playlist = self.etag = None
        self.playlisttime = time.time()
        self.headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        # Parse playlist on startup
        self.Playlistparser()
        # Schedule periodic updates if configured
        if config.updateevery:
            schedule(config.updateevery * 60, self.Playlistparser)

    def _source_data(self):
        def validate(body):
            data = json.loads(body)
            if not isinstance(data, list) or not any(
                isinstance(item, dict) and item.get('infohash') and item.get('name')
                for item in data
            ):
                raise ValueError('AcePL response contains no channels')
            return data

        with gevent.Timeout(10, False):
            try:
                with requests.get(config.url, headers=self.headers, proxies=config.proxies,
                                  timeout=(4, 6)) as response:
                    response.raise_for_status()
                    return validate(response.text), response.text
            except (requests.exceptions.RequestException, ValueError) as error:
                logging.warning('[Acepl]: Remote refresh failed: %s', error)
        cached = read_source('acepl.json')
        if cached:
            return validate(cached), None
        raise ValueError('AcePL is unavailable and has no saved valid response')

    def Playlistparser(self):
        try:
            data, fresh_body = self._source_data()
            playlist = PlaylistGenerator(m3uchanneltemplate=config.m3uchanneltemplate)
            channels, picons = {}, {}
            m = requests.auth.hashlib.md5()
            filtered = 0
            for channel in data:
                try:
                    infohash = channel.get('infohash', '').strip()
                    name = channel.get('name', '').strip()
                    availability = float(channel.get('availability', 0.0))
                    categories = channel.get('categories', [])
                    if not re.match(r'^[a-fA-F0-9]{40}$', infohash) or not name:
                        continue
                    if availability < config.min_availability or (
                        config.categories_filter and not any(cat in categories for cat in config.categories_filter)
                    ):
                        filtered += 1
                        continue
                    # The API publishes infohashes. Requested as a content id they never load.
                    url = 'infohash://' + infohash.lower()
                    base, counter = name, 2
                    while channels.get(name, url) != url:
                        name = '%s (%d)' % (base, counter)
                        counter += 1
                    if name in channels:
                        continue
                    playlist.addItem({
                        'name': name, 'tvg': name, 'tvgid': '',
                        'group': ', '.join(categories).title() if categories else 'Other',
                        'logo': '', 'url': quote(ensure_str(name), ''), 'availability': availability
                    })
                    channels[name] = url
                    picons[name] = ''
                    m.update(ensure_binary(name + url))
                except (AttributeError, TypeError, ValueError) as error:
                    logging.warning('[Acepl]: Invalid channel: %s', error)
            if not channels:
                raise ValueError('No usable AcePL channels; keeping previous playlist')
            self.playlist, self.channels, self.picons = playlist, channels, picons
            self.etag = '"' + m.hexdigest() + '"'
            self.playlisttime = time.time()
            if fresh_body is not None:
                save_source('acepl.json', fresh_body)
            logging.info('[Acepl]: Loaded %d channels (%d filtered, source=%s)',
                         len(channels), filtered, 'remote' if fresh_body is not None else 'saved response')
            return True
        except Exception as error:
            logging.error('[Acepl]: Cannot refresh playlist: %s', error)
            return False

    def handle(self, connection):
        logging.debug('[%s]: handle() called for path: %s' % (self.__class__.__name__, connection.path))
        # 30 minutes cache
        if not self.playlist or (time.time() - self.playlisttime > 30 * 60):
           logging.debug('[%s]: Refreshing playlist' % self.__class__.__name__)
           if not self.Playlistparser(): connection.send_error()

        # Default to m3u8 for better compatibility
        connection.ext = query_get(connection.query, 'ext', 'm3u8')
        logging.debug('[%s]: Request type: %s, ext: %s' % (self.__class__.__name__, connection.reqtype, connection.ext))

        # Handle individual channel requests (/acepl/channel/CHANNEL_NAME.ts or .m3u8)
        if connection.path.startswith('/{reqtype}/channel/'.format(**connection.__dict__)):
           # Accept both .ts and .m3u8 extensions for channels
           if not (connection.path.endswith('.ts') or connection.path.endswith('.m3u8')):
              connection.send_error(404, 'Invalid path: {path} - must end with .ts or .m3u8'.format(**connection.__dict__), logging.ERROR)
           # Extract channel name and determine the extension used
           basename = os.path.basename(connection.path)
           name = ensure_text(unquote(os.path.splitext(basename)[0]))
           # Use the extension from the request path
           connection.ext = basename.split('.')[-1] if '.' in basename else 'm3u8'
           url = self.channels.get(name)
           if url is None:
              connection.send_error(404, '[%s]: unknown channel: %s' % (self.__class__.__name__, name), logging.ERROR)
           connection.__dict__.update({'channelName': name,
                                       'channelIcon': self.picons.get(name),
                                       'path': {'acestream': '/content_id/%s/%s.%s' % (urlparse(url).netloc, name, connection.ext),
                                                'infohash' : '/infohash/%s/%s.%s' % (urlparse(url).netloc, name, connection.ext),
                                                'http'     : '/url/%s/%s.%s' % (quote(url,''), name, connection.ext),
                                                'https'    : '/url/%s/%s.%s' % (quote(url,''), name, connection.ext),
                                               }[urlparse(url).scheme]})
           connection.__dict__.update({'splittedpath': connection.path.split('/')})
           connection.__dict__.update({'reqtype': connection.splittedpath[1].lower()})
           return

        elif self.etag == connection.headers.get('If-None-Match'):
           logging.debug('[%s]: ETag matches. Return 304 to [%s]' % (self.__class__.__name__, connection.clientip))
           connection.send_response(304)
           connection.send_header('Connection', 'close')
           connection.end_headers()
           return

        else:
           logging.debug('[%s]: Exporting M3U playlist' % self.__class__.__name__)
           try:
              exported = self.playlist.exportm3u( hostport=connection.headers['Host'],
                                                  path='' if not self.channels else '/acepl/channel',
                                                  header=config.m3uheadertemplate,
                                                  query=connection.query
                                                 )
              logging.debug('[%s]: Playlist exported, size: %d bytes' % (self.__class__.__name__, len(exported)))
           except Exception as e:
              logging.error('[%s]: Error exporting playlist: %s' % (self.__class__.__name__, str(e)))
              connection.send_error(500, 'Error exporting playlist: %s' % str(e), logging.ERROR)
              return
           # Use proper Content-Type for M3U8
           content_type = 'audio/mpegurl; charset=utf-8'
           response_headers = {'Content-Type': content_type, 'Connection': 'close', 'Access-Control-Allow-Origin': '*'}
           try:
              h = connection.headers.get('Accept-Encoding').split(',')[0]
              compress_method = { 'zlib': zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS),
                                  'deflate': zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS),
                                  'gzip': zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16) }
              exported = compress_method[h].compress(exported) + compress_method[h].flush()
              response_headers['Content-Encoding'] = h
           except: pass
           response_headers['Content-Length'] = len(exported)
           if connection.request_version == 'HTTP/1.1':
              response_headers['ETag'] = self.etag
           connection.send_response(200)
           for key, value in response_headers.items():
              connection.send_header(key, value)
           connection.end_headers()
           connection.wfile.write(exported)
