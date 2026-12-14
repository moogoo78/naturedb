import os

from dotenv import load_dotenv

load_dotenv()

def is_portal_host(host, portal_host):
    """True when a request `Host` header names the portal.

    Both sides are normalized to the bare hostname before comparing, because a
    browser always puts the port in the Host header (`www.sh21.ml:5000`) while
    PORTAL_HOST may be configured with or without one. Production hid this: at
    :80/:443 the port is implicit and never sent, so a bare PORTAL_HOST matched
    -- but in dev on :5000 it silently 404'd. Mirrors the SCRIBE_HOSTS handling
    in blueprints/frontpage.py.

    PORTAL_HOST itself keeps its port: blueprints/api.py parses it back out to
    build loopback URLs for the institution-API proxy.
    """
    if not host or not portal_host:
        return False
    return host.split(':')[0] == portal_host.split(':')[0]


class Config(object):
    LANG_CODES = ('zh', 'en')
    DEFAULT_LANG_CODE = 'zh'
    # Cache-Control on anonymous public pages (frontpage.PUBLIC_CACHE_ENDPOINTS):
    # browsers keep them max_age seconds, CloudFront s_maxage seconds. An edit
    # shows up publicly within s_maxage. 0 turns the header off.
    PUBLIC_PAGE_MAX_AGE = 300
    PUBLIC_PAGE_S_MAXAGE = 3600
    TESTING = False
    DEBUG = True
    DATABASE_URI = 'postgresql+psycopg2://postgres:example@postgres:5432/naturedb'
    UPLOAD_FOLDER = '/uploads'
    MAX_CONTENT_LENGTH = 16 * 1000 * 1000 # 16MB, 1024*1024?

    PORTAL_HOST = os.getenv('PORTAL_HOST')
    SCRIBE_HOSTS = ('scribe.naturedb.org', 'scribe.sh21.ml')

    _scribe_origins = [f'https://{h}' for h in SCRIBE_HOSTS]
    if PORTAL_HOST:
        _scribe_subdomain = 'scribe.' + PORTAL_HOST.removeprefix('www.')
        _scribe_origins.append(f'http://{_scribe_subdomain}')
    # admin clients on other subdomains (e.g. https://greenhouse.biodiv.tw), comma-separated
    CORS_ORIGINS = _scribe_origins + [x.strip() for x in os.getenv('CORS_ALLOWED_ORIGINS', '').split(',') if x.strip()]

    SCRIBE_COLLECTION_LABELS = {
        1: 'HAST:vascular',
        2: 'HAST:alga',
        3: 'HAST:fungi',
        4: 'HAST:lichen',
        5: 'PPI',
        6: 'BISH:sample_material',
        7: 'BISH:barcode',
        8: 'ASIZ:fossil',
    }
    SECRET_KEY = 'no secret'
    SERVICE_KEY = os.getenv('SERVICE_KEY')

    WEB_ENV = os.getenv('WEB_ENV')
    #PREFERRED_URL_SCHEME = 'https'
    FRONTEND_SEARCH_VERSION = os.getenv('FRONTEND_SEARCH_VERSION')
    BACKEND_SEARCH_VERSION = os.getenv('BACKEND_SEARCH_VERSION')

    JWT_COOKIE_SECURE = False
    JWT_TOKEN_LOCATION = ['cookies']
    JWT_SECRET_KEY = SECRET_KEY
    JWT_ACCESS_TOKEN_EXPIRES = 1209600 # 2 weeks: 14 * 24 * 60 * 60
    # e.g. '.biodiv.tw' to share the login cookie with client subdomains; unset = this host only
    JWT_COOKIE_DOMAIN = os.getenv('JWT_COOKIE_DOMAIN') or None

    # AI label extractor (see openspec/changes/ai-label-extractor)
    FEATURE_AI_LABEL = os.getenv('FEATURE_AI_LABEL', 'false').lower() in ('true', '1', 'yes')
    ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY')
    AI_LABEL_DEFAULT_BACKEND = os.getenv('AI_LABEL_DEFAULT_BACKEND', 'remote')  # 'api' | 'remote'
    AI_LABEL_REMOTE_SOCKET = os.getenv('AI_LABEL_REMOTE_SOCKET', '/tmp/naturedb-ai-label.sock')
    AI_LABEL_REMOTE_TIMEOUT = int(os.getenv('AI_LABEL_REMOTE_TIMEOUT', '60'))
    AI_LABEL_RATE_PER_HOUR = int(os.getenv('AI_LABEL_RATE_PER_HOUR', '60'))

    # Google Analytics (GA4) dashboard summary (see app/helpers_analytics.py)
    FEATURE_GA_DASHBOARD = os.getenv('FEATURE_GA_DASHBOARD', 'false').lower() in ('true', '1', 'yes')
    GA4_PROPERTY_ID = os.getenv('GA4_PROPERTY_ID')          # numeric property id, NOT the G-XXXX measurement id
    GA4_CREDENTIALS_PATH = os.getenv('GA4_CREDENTIALS_PATH')  # path to the mounted service-account json key

class ProductionConfig(Config):
    SECRET_KEY = os.getenv('SECRET_KEY')
    JWT_COOKIE_SECURE = True
    JWT_SECRET_KEY = SECRET_KEY

class DevelopmentConfig(Config):
    DEBUG = True

class TestingConfig(Config):
    TESTING = True

