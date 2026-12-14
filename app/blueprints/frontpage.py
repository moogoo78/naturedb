import re

from flask import (
    Blueprint,
    request,
    render_template,
    jsonify,
    abort,
    g,
    redirect,
    url_for,
    current_app,
    session as flask_session,
)
from flask_login import current_user
from jinja2.exceptions import TemplateNotFound
from sqlalchemy import (
    desc,
    func,
    select,
)
import markdown

from app.database import session

from app.models.site import (
    Article,
    Site,
)
from app.models.collection import (
    Unit,
    Person,
    Collection,
    CollectionTaxonMap,
    Record,
    PersistentIdentifierUnit,
)
from app.models.taxon import (
    Taxon,
    TaxonTree,
    TaxonRelation,
)
from app.helpers import (
    get_current_site,
    get_site_stats,
    get_portal_stats,
    get_specimen,
    get_taxon_reference,
    get_taxon_unit_counts,
    public_specimen_conditions,
    site_taxon_tree_ids,
)
from app.helpers_query import (
    make_specimen_query,
)
from app.config import (
    Config,
    is_portal_host,
)

#frontend = Blueprint('frontend', __name__, url_prefix='/<lang_code>')
frontpage = Blueprint('frontpage', __name__)

DEFAULT_LANG_CODE = Config.DEFAULT_LANG_CODE

# Public pages a scraper walks by id. The page depends only on Host + path
# (locale comes from the path, see jinja_func.get_locale), so CloudFront can
# serve one rendered copy to every anonymous visitor.
PUBLIC_CACHE_ENDPOINTS = frozenset({
    'frontpage.specimen_detail',
    'frontpage.species_index',
    'frontpage.species_detail',
    'frontpage.data_search',
})


@frontpage.after_request
def set_public_cache_headers(response):
    if request.endpoint not in PUBLIC_CACHE_ENDPOINTS or 'Cache-Control' in response.headers:
        return response
    if current_user.is_authenticated:
        # /data renders admin edit links: a shared cache must never keep this copy
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    s_maxage = current_app.config.get('PUBLIC_PAGE_S_MAXAGE', 0)
    # A response that sets a cookie is per-visitor: caching it would hand the
    # cookie out. Blueprint hooks run before save_session, so the session cookie
    # is not in the headers yet: check whether the session was modified instead.
    sets_cookie = 'Set-Cookie' in response.headers or flask_session.modified
    if (request.method in ('GET', 'HEAD') and response.status_code == 200
            and s_maxage and not sets_cookie):
        max_age = current_app.config.get('PUBLIC_PAGE_MAX_AGE', 0)
        response.headers['Cache-Control'] = f'public, max-age={max_age}, s-maxage={s_maxage}'
    return response


@frontpage.url_defaults
def add_language_code(endpoint, values):
    #print('add code', endpoint, values, flush=True)
    if 'lang_code' in values or not 'lang_code' in g:
        return
    #else:
    #    values.setdefault('lang_code', g.lang_code)

    #if app.url_map.is_endpoint_expecting(endpoint, 'lang_code'):
    #    values['lang_code'] = g.lang_code
    #print('expect', current_app.url_map.is_endpoint_expecting(endpoint, 'lang_code'), flush=True)


@frontpage.url_value_preprocessor
def pull_lang_code(endpoint, values):
    #print('pull code', endpoint, values, request.path, flush=True)

    # API endpoints don't need lang negotiation
    if request.path.startswith('/api/'):
        if request and request.headers:
            if host := request.headers.get('Host'):
                if is_portal_host(host, current_app.config['PORTAL_HOST']):
                    g.site = '__PORTAL__'
                    return True
            if site := get_current_site(request):
                g.site = site
                return True
        return abort(404)

    lang_code = values.get('lang_code')
    if not lang_code:
        lang_code = request.accept_languages.best_match(['zh', 'en'])

    if lang_code not in current_app.config['LANG_CODES']:
        return abort(404)

    values.setdefault('lang_code', lang_code)
    g.lang_code = lang_code

    if request and request.headers:
        if host := request.headers.get('Host'):
            if host.split(':')[0] in current_app.config['SCRIBE_HOSTS']:
                if endpoint == 'frontpage.index':
                    g.site = '__SCRIBE__'
                    return True
                return abort(404)

            # go to portal
            if is_portal_host(host, current_app.config['PORTAL_HOST']):
                if request.path == '/' or request.path.startswith('/api/taxon-tree/'):
                    g.site = '__PORTAL__'
                    return True
                else:
                    return abort(404)

        if site := get_current_site(request):
            g.site = site
            return True

    return abort(404)

@frontpage.route('/', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>')
def index(lang_code):
    #current_app.logger.debug(f'{g.site.name}, {lang_code}')
    if g.site == '__SCRIBE__':
        return render_template('annotate/index.html')
    if g.site == '__PORTAL__':
        return render_template('landing.html', stats=get_portal_stats())
    else:
        stats = get_site_stats(g.site)
        features = Unit.query.filter(Unit.catalog_number!='', Unit.collection_id.in_(g.site.collection_ids), Unit.pub_status=='P').order_by(func.random()).limit(4).all()
        news = Article.query.filter(Article.site_id==g.site.id).order_by(desc(Article.publish_date)).limit(4).all()

        introductions = []
        if x := g.site.get_settings('site.introductions'):
            introductions = x

        if hasattr(g, 'site'):
            try:
                return render_template(
                    f'sites/{g.site.name}/index.html',
                    features=features,
                    news=news,
                    stats=stats,
                    introductions=introductions,
                )
            except TemplateNotFound:
                return render_template(
                    'index.html',
                    features=features,
                    news=news,
                    stats=stats,
                    introductions=introductions,
                )



        else:
            return 'index'

@frontpage.route('/ping', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/ping')
def ping(lang_code):
    return 'pong'

@frontpage.route('/news', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/news')
def news(lang_code):
    articles  = Article.query.filter(Article.site_id==g.site.id).order_by(desc(Article.publish_date)).limit(20).all()
    try:
        return render_template(f'sites/{g.site.name}/news.html', articles=articles)
    except TemplateNotFound:
        return render_template('news.html', articles=articles)

@frontpage.route('/about', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/about')
def about(lang_code):
    try:
        return render_template(f'sites/{g.site.name}/about.html')
    except TemplateNotFound:
        return render_template('about.html')

@frontpage.route('/pages/<path:name>', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/pages/<path:name>')
def page(lang_code, name=''):
    page_settings = g.site.get_settings('pages')
    if page_settings:
        if name in page_settings:
            page_name = name.replace('/', '_')
            try:
                return render_template(f'sites/{g.site.name}/page-{page_name}.html')
            except TemplateNotFound:
                return 'template not found'
    return 'page'


@frontpage.route('/articles/<article_id>', defaults={'lang_code': DEFAULT_LANG_CODE})
def article_detail(lang_code, article_id):
    article = Article.query.get(article_id)
    article.content_html = markdown.markdown(article.content, extensions=['attr_list'])

    try:
        return render_template(f'sites/{g.site.name}/article-detail.html', article=article)
    except TemplateNotFound:
        return render_template('article-detail.html', article=article)


@frontpage.route('/specimens/SpecimenDetailC.aspx', defaults={'lang_code': DEFAULT_LANG_CODE})
def specimen_detail_legacy(lang_code):
    # TODO: move to nginx conf
    if key := request.args.get('specimenOrderNum'):
        return redirect(url_for('frontpage.specimen_detail', record_key=f'HAST:{key}'))
        try:
            return render_template(f'sites/{g.site.name}/specimen-detail.html', entity=entity)
        except TemplateNotFound:
            return render_template('specimen-detail.html', entity=entity)

    return abort(404)

#@frontpage.route('/collections/<path:record_key>', defaults={'lang_code': DEFAULT_LANG_CODE})
#@frontpage.route('/<lang_code>/collections/<path:record_key>')
@frontpage.route('/guid/<path:record_key>', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/guid/<path:record_key>')
def guid_detail(record_key, lang_code):
    data = get_specimen(record_key, g.site.collection_ids)
    try:
        return render_template(f'sites/{g.site.name}/specimen-detail.html', data=data)
    except TemplateNotFound:
        return render_template('specimen-detail.html', data=data)

    return abort(404)

@frontpage.route('/specimens/<path:record_key>', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/specimens/<path:record_key>')
def specimen_detail(record_key, lang_code):
    data = get_specimen(record_key, g.site.collection_ids)
    try:
        return render_template(f'sites/{g.site.name}/specimen-detail.html', data=data)
    except TemplateNotFound:
        return render_template('specimen-detail.html', data=data)

    return abort(404)


@frontpage.route('/records/<int:record_id>', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/records/<int:record_id>')
def record_detail(record_id, lang_code):
    entity = None
    # TODO: 判斷domain
    try:
        id_ = int(record_id)
        entity = session.get(Record, id_)
    except ValueError:
        pass

    if entity:
        try:
            return render_template(f'sites/{g.site.name}/specimen-detail.html', entity=entity)
        except TemplateNotFound:
            return render_template('specimen-detail.html', entity=entity)

    return abort(404)


def _species_tree_id():
    '''Taxon tree of the site's species tab, else 404.

    The tab is switched on per site (setting frontend.species); the tree comes
    from collection_taxon_map, the same mapping admin and the taxa API use.
    '''
    site = g.site if isinstance(g.get('site'), Site) else None
    if not site or not site.get_settings('frontend.species'):
        abort(404)
    tree_ids = site_taxon_tree_ids(site)
    if len(tree_ids) != 1:
        # no mapping, or collections on different trees: one tree view cannot show both
        current_app.logger.warning('species tab: site %s maps to taxon trees %s, need exactly one',
                                   site.name, tree_ids)
        abort(404)
    return tree_ids[0]


def _taxon_label(t):
    '''Legacy trees store some family names upper-case (ASPLENIACEAE).'''
    name = t.full_scientific_name or t.canonical_name or ''
    return name.capitalize() if name.isupper() else name


def _render_site_template(template, **context):
    '''sites/<site>/<template> when the site overrides it, else the default.'''
    try:
        return render_template(f'sites/{g.site.name}/{template}', **context)
    except TemplateNotFound:
        return render_template(template, **context)


def _species_node(t, total, direct):
    return {
        'id': t.id,
        'rank': t.rank,
        'name': _taxon_label(t),
        'common': (t.common_name or '').split('|')[0],
        'count': total.get(t.id, 0),
        'has_children': total.get(t.id, 0) > direct.get(t.id, 0),
    }


_RANK_ORDER = {r: i for i, r in enumerate(
    ['kingdom', 'phylum', 'class', 'order', 'family', 'genus', 'section',
     'species', 'subspecies', 'variety', 'form'])}


def _rank_then_name(node):
    # higher ranks first (sections before species in a genus; orphans after families)
    return (_RANK_ORDER.get(node['rank'], 99), node['name'])


def _species_children(tree_id, parent_id, total, direct):
    '''Direct children of parent_id that have published specimens, as sorted tree nodes.'''
    return sorted(
        (_species_node(t, total, direct) for t in Taxon.query
         .join(TaxonRelation, TaxonRelation.child_id == Taxon.id)
         .filter(TaxonRelation.parent_id == parent_id, TaxonRelation.depth == 1,
                 Taxon.tree_id == tree_id, Taxon.id.in_(list(total)))),
        key=_rank_then_name)


@frontpage.route('/species', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/species')
def species_index(lang_code):
    tree_id = _species_tree_id()
    total, _ = get_taxon_unit_counts(g.site, tree_id)
    stats = {
        rank: n for rank, n in session.execute(
            select(Taxon.rank, func.count()).where(Taxon.id.in_(list(total)), Taxon.tree_id == tree_id)
            .group_by(Taxon.rank))
    } if total else {}
    return _render_site_template('species-index.html', stats=stats)


@frontpage.route('/api/species-tree/children')
def species_tree_children():
    '''One level of the site's species tree; only taxa with published
    specimens. No parent_id = the top rank present (families).'''
    tree_id = _species_tree_id()
    total, direct = get_taxon_unit_counts(g.site, tree_id)
    parent_id = request.args.get('parent_id', type=int)
    if parent_id is None:
        # NOT EXISTS, not NOT IN: child_id is nullable, so NOT IN cannot become
        # a hashed anti-join and rescans taxon_relation per row (~60 s).
        has_parent = select(TaxonRelation.id).where(
            TaxonRelation.child_id == Taxon.id, TaxonRelation.depth > 0).exists()
        nodes = Taxon.query.filter(Taxon.tree_id == tree_id, Taxon.id.in_(list(total)),
                                   ~has_parent).all()
        return jsonify(sorted((_species_node(t, total, direct) for t in nodes), key=_rank_then_name))
    return jsonify(_species_children(tree_id, parent_id, total, direct))


@frontpage.route('/species/<int:taxon_id>', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/species/<int:taxon_id>')
def species_detail(taxon_id, lang_code):
    tree_id = _species_tree_id()
    total, direct = get_taxon_unit_counts(g.site, tree_id)
    taxon = session.get(Taxon, taxon_id)
    if not taxon or taxon.tree_id != tree_id or not total.get(taxon.id):
        abort(404)

    lineage = [_species_node(p, total, direct) for p in taxon.get_parents() if total.get(p.id)]
    children = _species_children(tree_id, taxon.id, total, direct)
    # root-level taxa have no parent: listing all root families as siblings is noise
    siblings = _species_children(tree_id, lineage[-1]['id'], total, direct) if lineage else []

    in_taxon = (Record.proxy_taxon_id == taxon.id) | Record.proxy_taxon_id.in_(
        select(TaxonRelation.child_id).where(TaxonRelation.parent_id == taxon.id))
    published = [*public_specimen_conditions(g.site.collection_ids), in_taxon]
    units = (Unit.query.join(Record, Unit.record_id == Record.id).filter(*published)
             .order_by(Unit.cover_image_id.is_(None), Record.collect_date.desc().nullslast(), Unit.id.desc())
             .limit(12).all())

    reference = None
    if ref_conf := g.site.get_settings('frontend.taxon.reference'):
        reference = get_taxon_reference(taxon, ref_conf)

    return _render_site_template(
        'species-detail.html',
        taxon=taxon,
        name=_taxon_label(taxon),
        common=(taxon.common_name or '').split('|')[0],
        lineage=lineage,
        children=children,
        siblings=siblings,
        count=total.get(taxon.id, 0),
        units=units,
        reference=reference,
    )


@frontpage.route('/taxa', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/taxa')
def taxa_index(lang_code):
    taxa_query = Taxon.query.filter(Taxon.rank=='family')
    maps = CollectionTaxonMap.query.filter(
        CollectionTaxonMap.collection_id.in_([x.id for x in g.site.collections])
    ).all()
    if maps:
        tree_ids = list({m.taxon_tree_id for m in maps})
        taxa_query = taxa_query.filter(Taxon.tree_id.in_(tree_ids))
    taxa = taxa_query.order_by(Taxon.full_scientific_name).all()

    try:
        return render_template(f'sites/{g.site.name}/taxa-index.html', taxa=taxa)
    except TemplateNotFound:
        return render_template('taxa-index.html', taxa=taxa)

@frontpage.route('/specimen-image/<entity_key>')
def specimen_image(locale, entity_key):
    keys = entity_key.split(':')
    cat_num = keys[1]
    # delete leading 0
    m = re.search(r'(^0+)(.+)', keys[1])
    if m:
        cat_num = m.group(2)

    if u := Unit.query.filter(Unit.catalog_number==cat_num).first():
        return render_template('specimen-image.html', unit=u)
    else:
        first_3 = cat_num[0:3]
        img_url = f'http://brmas-pub.s3-ap-northeast-1.amazonaws.com/hast/{first_3}/S_{cat_num}_s.jpg'
        return render_template('specimen-image.html', image_url=img_url)

@frontpage.route('/data', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/data')
def data_search(lang_code):
    #print(mimetypes.knownfiles, flush=True)
    options = {
        'type_status': [],
        'family': [],
        'collections': [{'value': x.id, 'text': x.label} for x in g.site.collections],
    }
    options['type_status'] = [{'value': x[0], 'text': x[1].upper()} for x in Unit.TYPE_STATUS_OPTIONS]
    family_query = Taxon.query.filter(Taxon.rank=='family', Taxon.is_accepted==True)
    maps = CollectionTaxonMap.query.filter(
        CollectionTaxonMap.collection_id.in_([x.id for x in g.site.collections])
    ).all()
    if maps:
        tree_ids = list({m.taxon_tree_id for m in maps})
        family_query = family_query.filter(Taxon.tree_id.in_(tree_ids))
    family_list = family_query.all()

    for x in family_list:
        d = x.to_dict()
        options['family'].append({'value': d['id'], 'text': d['display_name']})

    api_url = request.root_url
    # flask's request in prod env request.base_url will generate 'http' not 'https'
    if current_app.config['WEB_ENV'] != 'dev':
        if api_url[0:5] == 'http:':
            api_url = api_url.replace('http:', 'https:')
    # logged-in admin users get inline edit links into the admin record form
    is_admin = current_user.is_authenticated
    try:
        return render_template(f'sites/{g.site.name}/data-search.html', options=options, SEARCH_API_URL=api_url, is_admin=is_admin)
    except TemplateNotFound:
        return render_template('data-search.html', options=options, SEARCH_API_URL=api_url, is_admin=is_admin)

@frontpage.route('/api/taxon-tree/trees')
def taxon_tree_list():
    collection_id = request.args.get('collection_id', type=int)
    if collection_id:
        maps = CollectionTaxonMap.query.filter(
            CollectionTaxonMap.collection_id == collection_id
        ).all()
        # Deduplicate trees, include root taxon info
        seen = {}
        results = []
        for m in maps:
            tree = m.taxon_tree
            if not tree:
                continue
            if tree.id not in seen:
                seen[tree.id] = {
                    'id': tree.id,
                    'name': tree.name,
                    'hierarchy': tree.hierarchy or Taxon.RANK_HIERARCHY_MAJOR,
                    'roots': [],
                }
            seen[tree.id]['roots'].append({
                'taxon_id': m.taxon_id,
                'name': m.taxon.full_scientific_name if m.taxon else None,
            })
        return jsonify(list(seen.values()))
    else:
        trees = session.query(TaxonTree).order_by(TaxonTree.id).all()
        return jsonify([{
            'id':        t.id,
            'name':      t.name,
            'hierarchy': t.hierarchy or Taxon.RANK_HIERARCHY_MAJOR,
        } for t in trees])


@frontpage.route('/api/taxon-tree/children')
def taxon_tree_children():
    tree_id   = request.args.get('tree_id', type=int)
    collection_id = request.args.get('collection_id', type=int)
    parent_id = request.args.get('parent_id', type=int)
    # optional rank filter, one or comma-separated (e.g. "section,species").
    # With parent_id it matches descendants at any depth, since optional ranks
    # (section) sit between genus and species.
    ranks = [x.strip() for x in request.args.get('rank', '').split(',') if x.strip()]

    # Resolve tree_id from collection's taxon map if not explicitly provided
    if not tree_id and collection_id:
        first_map = CollectionTaxonMap.query.filter(
            CollectionTaxonMap.collection_id == collection_id
        ).first()
        if first_map:
            tree_id = first_map.taxon_tree_id
    if not tree_id:
        return jsonify([])

    tree = session.get(TaxonTree, tree_id)
    rank_order = tree.hierarchy if tree and tree.hierarchy else Taxon.RANK_HIERARCHY_MAJOR
    rank_index = {rank: i for i, rank in enumerate(rank_order)}

    if parent_id is None:
        root_taxa = []
        if collection_id:
            maps = CollectionTaxonMap.query.filter(
                CollectionTaxonMap.collection_id == collection_id,
                CollectionTaxonMap.taxon_tree_id == tree_id,
            ).all()
            # Specific root taxa from map; NULL taxon_id means use whole tree
            if not any(m.taxon_id is None for m in maps):
                root_taxa = [m.taxon for m in maps if m.taxon_id and m.taxon]

        if ranks:
            query = session.query(Taxon).filter(Taxon.tree_id == tree_id, Taxon.rank.in_(ranks))
            if root_taxa:
                # stay inside the collection's root taxa (depth 0 = the root itself)
                query = query.filter(Taxon.id.in_(
                    session.query(TaxonRelation.child_id).filter(
                        TaxonRelation.parent_id.in_([x.id for x in root_taxa]))))
            nodes = query.all()
        elif root_taxa:
            nodes = root_taxa
        else:
            # No specific roots or whole tree — fall back to top rank
            nodes = session.query(Taxon).filter(
                Taxon.tree_id == tree_id,
                Taxon.rank == rank_order[0],
            ).all()
    elif ranks:
        nodes = (
            session.query(Taxon)
            .join(TaxonRelation, TaxonRelation.child_id == Taxon.id)
            .filter(
                TaxonRelation.parent_id == parent_id,
                TaxonRelation.depth > 0,
                Taxon.rank.in_(ranks),
            )
            .all()
        )
    else:
        rels = (
            session.query(TaxonRelation)
            .filter(
                TaxonRelation.parent_id == parent_id,
                TaxonRelation.depth == 1,
                TaxonRelation.child_id != parent_id,
            )
            .join(Taxon, TaxonRelation.child_id == Taxon.id)
            .all()
        )
        nodes = [r.child for r in rels]

    # Sort by hierarchy rank order, then name
    nodes.sort(key=lambda n: (rank_index.get(n.rank, 999), n.full_scientific_name or ''))

    # Determine which nodes have children
    node_ids = [n.id for n in nodes]
    child_ids_with_kids = set()
    if node_ids:
        child_ids_with_kids = {
            r.parent_id
            for r in session.query(TaxonRelation.parent_id).filter(
                TaxonRelation.depth == 1,
                TaxonRelation.parent_id.in_(node_ids),
                TaxonRelation.parent_id != TaxonRelation.child_id,
            ).all()
        }

    return jsonify([{
        'id':           n.id,
        'rank':         n.rank,
        'name':         n.full_scientific_name,
        'common':       n.common_name,
        'has_children': n.id in child_ids_with_kids,
    } for n in nodes])


@frontpage.route('/test-entity/<key>', defaults={'lang_code': DEFAULT_LANG_CODE})
@frontpage.route('/<lang_code>/test-entity/<key>')
def test_entity(lang_code, key):
    data = {
        'record_id': 0,
        'unit_id': 0,
        'catalog_number': 0,
    }
    if 'ark:' in key:
        pass
    elif ':' in key:
        klist = key.split(':')
        stmt = (
            select(Collection.id)
            .select_from(Site)
            .join(Collection)
            .where(Site.name == klist[0].lower())
        )
        collection_ids = session.execute(stmt).all()
        stmt2 = (
            select(Record, Unit)
            .join(Unit)
            .where(Unit.catalog_number==klist[1])
        )
        entities = session.execute(stmt2).first()
        data.update({
            'record_id': entities[0].id,
            'unit_id': entities[1].id,
            'info': entities[0].get_info(),
            'catalog_number': klist[1],
        })

    return jsonify(data)
