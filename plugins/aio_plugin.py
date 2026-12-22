# -*- coding: utf-8 -*-
'''
All-In-One (AIO) Playlist Plugin
http://ip:port/aio
'''
__author__ = 'AIO'

import logging
import re
import time
import unicodedata
from urllib3.packages.six.moves.urllib.parse import quote
from urllib3.packages.six import ensure_str, ensure_binary
from PlaylistGenerator import PlaylistGenerator
import config.aio as config


CATEGORY_ORDER = (
    'Deportes',
    'Generalistas',
    'Noticias',
    'Cine y Series',
    'Infantil',
    'Documentales',
    'Musica',
    'Regional',
    'Internacional',
    'Adultos',
    'Religion',
    'Otros',
)

CATEGORY_ALIASES = (
    ('Adultos', ('adult', 'adultos', 'erotic', 'xxx', '18+', '+18', 'porn')),
    ('Deportes', ('sport', 'sports', 'deporte', 'deportes', 'futbol', 'football', 'soccer', 'laliga', 'liga', 'champions', 'dazn', 'tenis', 'tennis', 'f1', 'formula', 'motogp', 'moto gp', 'nba', 'nfl', 'mundial')),
    ('Infantil', ('kids', 'kid', 'infantil', 'child', 'children', 'cartoon', 'disney', 'nick', 'boing', 'clan')),
    ('Cine y Series', ('movie', 'movies', 'cine', 'cinema', 'film', 'films', 'pelicula', 'peliculas', 'series', 'serie', 'vod', 'hbo', 'fox', 'axn', 'tnt', 'amc', 'warner', 'paramount', 'comedy')),
    ('Documentales', ('documental', 'documentales', 'documentary', 'docs', 'discovery', 'nat geo', 'national geographic', 'history', 'historia', 'ciencia', 'science', 'travel', 'viajar')),
    ('Noticias', ('news', 'noticias', 'informativos', '24h', '24 horas', 'cnn', 'euronews', 'bbc', 'sky news')),
    ('Musica', ('music', 'musica', 'musical', 'mtv', 'vh1', 'mezzo', 'radio')),
    ('Religion', ('religion', 'religious', 'religioso', 'religiosos', 'iglesia')),
    ('Regional', ('regional', 'regionales', 'local', 'locales', 'autonomicas', 'autonomica')),
    ('Internacional', ('international', 'internacional', 'world', 'latino', 'latam', 'usa', 'uk', 'france', 'italy', 'portugal')),
    ('Generalistas', ('general', 'generalista', 'generalistas', 'nacional', 'nacionales', 'tv')),
)

SPANISH_GENERALISTS = (
    'la 1', 'la1', 'la 2', 'la2', 'antena 3', 'antena3', 'cuatro',
    'telecinco', 'la sexta', 'lasexta', 'atreseries', 'fdf', 'energy',
    'neox', 'nova', 'bemad', 'divinity', 'dmax', 'mega', 'trece',
)


def _ascii_lower(value):
    value = ensure_str(value or '')
    value = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode('ascii')
    return value.lower()


def _clean_display_name(name):
    name = ensure_str(name or '').strip()
    name = re.sub(r'^[\W_]+', '', name, flags=re.UNICODE)
    name = re.sub(r'\s+', ' ', name)
    name = re.sub(r'\s*[\[(](?:newera|elcano|af1c1onados|misterchire|acepl|aio|backup|reserva|opcion\s*\d+|source\s*\d+)[\])]\s*$', '', name, flags=re.IGNORECASE)
    return name.strip() or 'Canal sin nombre'


def _canonical_channel_name(name):
    name = _ascii_lower(_clean_display_name(name))
    name = re.sub(r'\([^)]*\b(?:backup|reserva|opcion|option|source|newera|elcano|af1c1onados|misterchire|acepl)\b[^)]*\)', ' ', name)
    name = re.sub(r'\[[^\]]*\b(?:backup|reserva|opcion|option|source|newera|elcano|af1c1onados|misterchire|acepl)\b[^\]]*\]', ' ', name)
    name = re.sub(r'\s+(?:uhd|fhd|qhd|hd|sd|4k|8k|1080p|720p|50fps|60fps)\b', ' ', name)
    name = re.sub(r'\s+(?:backup|reserva|opcion|option|source|mirror|ace|acestream)\s*\d*$', ' ', name)
    name = re.sub(r'\s+\(\d+\)$', ' ', name)
    name = re.sub(r'[^a-z0-9]+', ' ', name)
    return re.sub(r'\s+', ' ', name).strip()


def _content_id_from_url(url):
    match = re.search(r'/content_id/([a-fA-F0-9]{40})/', url or '')
    if match:
        return match.group(1).lower()
    match = re.search(r'acestream://([a-fA-F0-9]{40})', url or '', re.IGNORECASE)
    if match:
        return match.group(1).lower()
    return None


def _clean_attr_value(value):
    return ensure_str(value or '').replace('"', "'").strip()


def _best_category_from_text(*parts):
    text = _ascii_lower(' '.join([p for p in parts if p]))
    text = re.sub(r'[^a-z0-9+]+', ' ', text)

    for category, aliases in CATEGORY_ALIASES:
        for alias in aliases:
            if re.search(r'(^|\s)%s($|\s)' % re.escape(alias), text):
                return category

    for channel in SPANISH_GENERALISTS:
        if re.search(r'(^|\s)%s($|\s)' % re.escape(channel), text):
            return 'Generalistas'

    return 'Otros'


def _category_sort_key(group):
    try:
        return CATEGORY_ORDER.index(group)
    except ValueError:
        return len(CATEGORY_ORDER)


def _quality_score(name):
    lowered = _ascii_lower(name)
    if re.search(r'\b(?:4k|uhd|2160p)\b', lowered):
        return 4
    if re.search(r'\b(?:fhd|1080p)\b', lowered):
        return 3
    if re.search(r'\bhd\b', lowered):
        return 2
    return 1


def _item_score(item):
    score = _quality_score(item.get('name', ''))
    if item.get('tvgid'):
        score += 2
    if item.get('logo'):
        score += 1
    return score


def normalize_aio_item(item):
    normalized = item.copy()
    rawgroup = _clean_attr_value(normalized.get('rawgroup') or normalized.get('group') or '')
    normalized['name'] = _clean_display_name(normalized.get('name'))
    normalized['tvg'] = _clean_display_name(normalized.get('tvg') or normalized['name'])
    normalized['group'] = _best_category_from_text(normalized.get('group', ''), normalized['name'], normalized.get('tvg', ''))
    normalized['rawgroup'] = rawgroup or normalized['group']
    normalized['tvgid'] = ensure_str(normalized.get('tvgid', '') or '').strip()
    normalized['logo'] = normalized.get('logo') or ''
    normalized['_content_id'] = _content_id_from_url(normalized.get('url'))
    return normalized


def sort_aio_items(itemlist):
    return sorted(itemlist, key=lambda item: (
        _category_sort_key(item.get('group', 'Otros')),
        _canonical_channel_name(item.get('name', '')),
        item.get('name', '')
    ))


class Aio(object):
    
    handlers = ('aio',)

    def __init__(self, AceConfig, AceProxy):
        self.AceConfig = AceConfig
        self.AceProxy = AceProxy
        self.logger = logging.getLogger('AIO')

    def handle(self, connection):
        self.logger.debug('Generating AIO playlist for client: %s' % connection.clientip)

        clean_items = []
        seen_exact_items = set()

        # Iterate over all loaded plugins in the proxy
        processed_plugins = set()

        # Sorted keys for consistent order in playlist
        sorted_handlers = sorted(self.AceProxy.pluginshandlers.keys())

        # Log which plugins will be included
        if config.included_plugins is None:
            self.logger.debug('AIO mode: Including all enabled plugins')
        else:
            self.logger.debug('AIO mode: Including only: %s' % ', '.join(config.included_plugins))

        for handler_name in sorted_handlers:
            plugin = self.AceProxy.pluginshandlers[handler_name]

            # Skip system plugins and self
            if handler_name in ('aio', 'stat', 'statplugin', 'torrenttv_api'):
                continue

            # Skip if not in included list (if list is specified)
            if config.included_plugins is not None:
                if handler_name.lower() not in config.included_plugins:
                    self.logger.debug('Skipping plugin %s (not in AIO_PLUGINS filter)' % handler_name)
                    continue

            # Avoid processing the same plugin instance twice (one plugin can have multiple handlers)
            if id(plugin) in processed_plugins:
                continue
            processed_plugins.add(id(plugin))
            
            try:
                count = 0
                # Method 1: High Fidelity (PlaylistGenerator based plugins like NewEra, Elcano, MisterChire)
                # We extract from the internal itemlist to preserve original groups and logos
                if hasattr(plugin, 'playlist') and hasattr(plugin.playlist, 'itemlist'):
                    for item in plugin.playlist.itemlist:
                        new_item = item.copy()
                        
                        # Fix URL: if it's a local name, resolve it to direct AceStream URL
                        if hasattr(plugin, 'channels') and new_item['name'] in plugin.channels:
                            new_item['url'] = plugin.channels[new_item['name']]
                        
                        # Fallback for group if empty
                        if not new_item.get('group'):
                            new_item['group'] = handler_name.capitalize()
                        
                        clean_items.append(normalize_aio_item(new_item))
                        count += 1
                        
                # Method 2: Fallback (Simple dict based plugins)
                elif isinstance(getattr(plugin, 'channels', None), dict):
                    for name, url in plugin.channels.items():
                        clean_items.append(normalize_aio_item({
                            'name': name,
                            'url': url,
                            'group': handler_name.capitalize(), # Use Plugin Name as group
                            'logo': plugin.picons.get(name) if hasattr(plugin, 'picons') else ''
                        }))
                        count += 1
                        
                self.logger.debug('Added %d channels from plugin %s' % (count, handler_name))
                
            except Exception as e:
                self.logger.error('Error extracting channels from %s: %s' % (handler_name, repr(e)))

        final_items = []
        for item in clean_items:
            exact_key = (item.get('_content_id') or item.get('url'), _canonical_channel_name(item.get('name', '')))
            if exact_key in seen_exact_items:
                continue
            seen_exact_items.add(exact_key)
            final_items.append(item)

        # Create a fresh generator for this request with clean category ordering.
        generator = PlaylistGenerator(
            m3uchanneltemplate=config.m3uchanneltemplate,
            sort=sort_aio_items
        )
        for item in final_items:
            item.pop('_content_id', None)
            generator.addItem(item)

        self.logger.debug('AIO cleanup: %d raw channels, %d after exact dedupe' % (len(clean_items), len(final_items)))

        # Export the combined playlist
        try:
            exported = generator.exportm3u(
                hostport=connection.headers['Host'],
                header=config.m3uheadertemplate,
                query=connection.query
            )
            
            connection.send_response(200)
            connection.send_header('Content-Type', 'audio/mpegurl; charset=utf-8')
            connection.send_header('Content-Length', len(exported))
            connection.send_header('Connection', 'close')
            connection.end_headers()
            connection.wfile.write(exported)
            
        except Exception as e:
            self.logger.error('Error exporting AIO playlist: %s' % repr(e))
            connection.send_error(500, 'AIO Generation Error')
