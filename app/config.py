from __future__ import annotations
import os
from pathlib import Path

DATA_DIR = Path(os.getenv('DOWNLOAD_DIR', '/download')).resolve()
PORT = int(os.getenv('PORT', '8787'))
AUTO_DISCOVER = os.getenv('AUTO_DISCOVER', 'true').lower() in {'true', '1', 'yes'}
AUTO_COLLECT = os.getenv('AUTO_COLLECT', 'true').lower() in {'true', '1', 'yes'}
WASP_SERVER_URL = os.getenv('WASP_SERVER_URL', '').strip()
WASP_SCAN_HOURS = max(1, int(os.getenv('WASP_SCAN_HOURS', '6')))
PRIORITY_POLL_SECONDS = max(300, int(os.getenv('PRIORITY_POLL_SECONDS', '600')))
SOURCE_REQUEST_INTERVAL = max(1.5, float(os.getenv('SOURCE_REQUEST_INTERVAL', '2.0')))
SOURCE_TIMEOUT = float(os.getenv('SOURCE_TIMEOUT', '20'))
MAX_IMAGES_PER_ARTIST = min(50, max(1, int(os.getenv('MAX_IMAGES_PER_ARTIST', '50'))))
MAX_STORAGE_BYTES = max(1, float(os.getenv('MAX_STORAGE_GB', '20'))) * 1_000_000_000
MAX_IMAGE_BYTES = max(1, float(os.getenv('MAX_IMAGE_MB', '8'))) * 1_000_000
MAX_TRACKS = 500_000
MAX_GALLERY_PAGES = 10
IMAGE_HOSTS = frozenset({
    'lastfm.freetls.fastly.net',
    'lastfm-img.freetls.fastly.net',
    'lastfm-img2.akamaized.net',
})


PUBLIC_BASE_URL = os.getenv('POLLENFORAGER_PUBLIC_BASE_URL',os.getenv('BIOSCRAPPER_PUBLIC_BASE_URL','')).rstrip('/')
