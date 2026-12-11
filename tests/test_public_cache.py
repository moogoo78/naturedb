"""Cache-Control on public pages, so CloudFront can absorb scraper traffic.

Runs against the dev DB with the HAST site.
"""
import pytest

HAST = {'Host': 'hast.localhost'}


@pytest.fixture()
def specimen_path(app):
    with app.app_context():
        from app.models.collection import Unit
        from app.models.site import Site
        site = Site.query.filter(Site.name == 'hast').first()
        if not site:
            pytest.skip('no hast site')
        unit = Unit.query.filter(Unit.collection_id.in_(site.collection_ids),
                                 Unit.pub_status == 'P', Unit.catalog_number != '').first()
        if not unit:
            pytest.skip('no published hast unit')
        return f'/specimens/HAST:{unit.catalog_number}'


def _cache_control(client, path):
    r = client.get(path, headers=HAST)
    return r.status_code, r.headers.get('Cache-Control'), r.headers.get('Set-Cookie')


class TestPublicCacheHeaders:
    def test_specimen_page_is_public(self, client, specimen_path):
        for path in (specimen_path, f'/en{specimen_path}'):
            status, cc, cookie = _cache_control(client, path)
            assert status == 200, path
            assert cookie is None, path
            assert cc == 'public, max-age=300, s-maxage=3600', path

    def test_data_page_is_public(self, client):
        status, cc, cookie = _cache_control(client, '/data')
        assert status == 200
        assert cookie is None
        assert cc.startswith('public,')

    def test_species_page_is_public(self, client):
        roots = client.get('/api/species-tree/children', headers=HAST).get_json() or []
        if not roots:
            pytest.skip('no species tree')
        status, cc, cookie = _cache_control(client, f'/species/{roots[0]["id"]}')
        assert status == 200
        assert cookie is None
        assert cc.startswith('public,')

    def test_session_write_is_not_public(self, app, client, specimen_path):
        @app.before_request
        def touch_session():
            from flask import session
            session['seen'] = 1
        status, cc, cookie = _cache_control(client, specimen_path)
        assert status == 200
        assert cookie is not None
        assert cc is None

    def test_redirect_is_not_marked_public(self, client, specimen_path):
        # /zh/... 308s to the unprefixed canonical url
        status, cc, _ = _cache_control(client, f'/zh{specimen_path}')
        assert status == 308
        assert cc is None

    def test_missing_specimen_is_not_cached(self, client):
        status, cc, _ = _cache_control(client, '/specimens/HAST:no-such-unit-0')
        assert status != 200
        assert cc is None or 'public' not in cc

    def test_other_pages_untouched(self, client):
        r = client.get('/api/species-tree/children', headers=HAST)
        assert 'public' not in (r.headers.get('Cache-Control') or '')

    def test_logged_in_is_private(self, app, client, specimen_path):
        with app.app_context():
            from app.models.site import User
            user = User.query.first()
            if not user:
                pytest.skip('no user')
            user_id = str(user.id)
        with client.session_transaction(headers=HAST) as s:  # cookie must be on the site host
            s['_user_id'] = user_id
            s['_fresh'] = True
        for path in ('/data', specimen_path):
            r = client.get(path, headers=HAST)
            assert r.headers.get('Cache-Control') == 'private, no-store', path

    def test_disabled_by_config(self, app, client, specimen_path):
        app.config['PUBLIC_PAGE_S_MAXAGE'] = 0
        _, cc, _ = _cache_control(client, specimen_path)
        assert cc is None
