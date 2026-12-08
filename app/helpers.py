import re
from decimal import Decimal

import requests

from flask import (
    render_template,
    abort,
    request,
    current_app,
)

from sqlalchemy import(
    inspect,
    desc,
    func,
    select,
)
from app.database import (
    session,
    ModelHistory,
)
from app.models.site import Site, Organization
from app.models.collection import (
    Collection,
    Unit,
    Record,
    RecordGeologicalContext,
    Identification,
    RecordNamedAreaMap,
    AssertionType,
    RecordAssertion,
    UnitAssertion,
    UnitAnnotation,
    RecordAnnotation,
    Project,
    AnnotationType,
    Annotation,
    RecordGroup,
    TrackingTag,
    Transaction,
    UnitRelationship,
    Person,
    AreaClass,
    MultimediaObject,
    CollectionTaxonMap,
    person_group_map,
)
from app.models.taxon import Taxon, TaxonRelation
from app.models.pid import (
    ArkNaan,
)
from app.utils import (
    get_cache,
    set_cache,
    strip_catalog_zeros,
)

def get_portal_stats():
    """Platform-wide totals for the portal landing page.

    Counted across every site, not one site's collections, so this is the only
    stats call that ignores site scoping. Cached for a day behind Redis for the
    same reason get_site_stats is: these are unindexed COUNT(*) scans over
    ~180k rows each, and the landing page is public and unauthenticated.
    """
    CACHE_KEY = 'portal-stats'
    CACHE_EXPIRE = 86400  # 1 day: 60 * 60 * 24

    if x := get_cache(CACHE_KEY):
        current_app.logger.debug('get_portal_stats via cache')
        return x

    stats = {
        'units': session.query(func.count(Unit.id)).scalar() or 0,
        'records': session.query(func.count(Record.id)).scalar() or 0,
        'multimedia': session.query(func.count(MultimediaObject.id)).scalar() or 0,
        'taxa': session.query(func.count(Taxon.id)).scalar() or 0,
        'sites': session.query(func.count(Site.id)).scalar() or 0,
        'collections': session.query(func.count(Collection.id)).scalar() or 0,
    }
    set_cache(CACHE_KEY, stats, CACHE_EXPIRE)
    current_app.logger.debug('get_portal_stats and save to cache')

    return stats

def get_site_stats(site):
    CACHE_KEY = f'site-{site.name}-stats'
    CACHE_EXPIRE = 86400 # 1 day: 60 * 60 * 24
    stats = None

    if x := get_cache(CACHE_KEY):
        stats = x
        current_app.logger.debug(f'get_site_stats via cache')
    else:
        stats = get_site_stats_now(site)
        set_cache(CACHE_KEY, stats, CACHE_EXPIRE)
        current_app.logger.debug(f'get_site_stats and save to cache')

    return stats

def get_site_stats_now(site):
    record_query = session.query(
        Collection.label, func.count(Record.collection_id)
    ).select_from(
        Record
    ).join(
        Record.collection
    ).group_by(
        Collection
    ).filter(
        Collection.site_id==site.id
    ).order_by(
        Collection.sort, Collection.id
    )

    unit_query = session.query(
        Collection.label, func.count(Unit.collection_id)
    ).select_from(
        Unit
    ).join(
        Unit.collection
    ).group_by(
        Collection
    ).filter(
        Collection.site_id==site.id
    ).order_by(
        Collection.sort, Collection.id
    )
    catalog_number_query = unit_query.filter(Unit.catalog_number!='')

    media_query = session.query(
        Collection.label, func.count(Unit.collection_id)
    ).join(
        Unit,
        Unit.collection_id==Collection.id
    ).join(
        MultimediaObject,
        MultimediaObject.unit_id==Unit.id
    ).group_by(
        Collection
    ).filter(
        Collection.site_id==site.id
    ).order_by(
        Collection.sort, Collection.id
    )
    #stmt = select(Collection.label, func.count(Unit.collection_id)).join(MultimediaObject)

    #stats = {
    #    'record_count': Record.query.filter(Record.collection_id.in_(collection_ids)).count(),
    #'record_lack_unit_count': Record.query.join(Unit, full=True).filter(Unit.id==None, Unit.collection_id.in_(collection_ids)).count(),
    #    'unit_count': Unit.query.filter(Unit.collection_id.in_(collection_ids)).count(),
    #    'unit_catalog_number_count': Unit.query.filter(Unit.catalog_number!='', Unit.collection_id.in_(collection_ids)).count(),
    #}

    record_total = 0
    unit_total = 0
    catalog_number_total = 0
    media_total = 0
    datasets = []

    # TODO
    bg_colors = [
        'rgba(255, 99, 132, 0.2)',
        'rgba(255, 159, 64, 0.2)',
        'rgba(54, 162, 235, 0.2)',
        'rgba(153, 102, 255, 0.2)',
        '#c7d5c6',
        '#e1e1e1',
    ];
    collections = Collection.query.filter(Collection.site==site).order_by('sort').all()
    for i, v in enumerate(collections):
        datasets.append({
            'label': v.label,
            'data': [0, 0, 0, 0],
            'borderWidth': 1,
            'backgroundColor': bg_colors[ i % len(bg_colors)],
        })
    for d in record_query.all():
        record_total += d[1]
        for i, v in enumerate(datasets):
            if v.get('label') == d[0]:
                datasets[i]['data'][0] = d[1]

    for d in unit_query.all():
        unit_total += d[1]
        for i, v in enumerate(datasets):
            if v.get('label') == d[0]:
                datasets[i]['data'][1] = d[1]

    for d in catalog_number_query.all():
        catalog_number_total += d[1]
        for i, v in enumerate(datasets):
            if v.get('label') == d[0]:
                datasets[i]['data'][2] = d[1]

    for d in media_query.all():
        media_total += d[1]
        for i, v in enumerate(datasets):
            if v.get('label') == d[0]:
                datasets[i]['data'][3] = d[1]

    #print (datasets)
    return {
        'datasets': datasets,
        'record_total': record_total,
        'unit_total': unit_total,
        'media_total': media_total,
        'catalog_number_total': catalog_number_total,
    }


def set_attribute_values(attr_type, collection_id, obj_id, values):
    changes = {}
    for name, value in values.items():
        a_type = None
        if '-assertion' in attr_type:
            a_type = AssertionType.query.filter(AssertionType.name==name, AssertionType.collection_id==collection_id).one()
        elif '-annotation' in attr_type:
            a_type = AnnotationType.query.filter(AnnotationType.name==name, AnnotationType.collection_id==collection_id).one()

        do = {
            'action': '',
            'new_val': '',
            'option_id': 0,
            'obj': None,
        }
        # determine what to do
        if value:
            if m:= re.match(r'(\[[0-9]+\])?__(.*)__([0-9]*)', value):
                if m[2]:
                    do['new_val'] = m[2]
                if m[3]:
                    do['option_id'] = int(m[3])

                if m[1]:
                    do['action'] = 'DIFF'
                    if attr_type == 'record-assertion':
                        do['obj'] = session.get(RecordAssertion, m[1][1:-1]) # take off [ ]
                    elif attr_type == 'unit-assertion':
                        do['obj'] = session.get(UnitAssertion, m[1][1:-1]) # take off [ ]
                    elif attr_type == 'unit-annotation':
                        do['obj'] = session.get(UnitAnnotation, m[1][1:-1]) # take off [ ]
                    elif attr_type == 'record-annotation':
                        do['obj'] = session.get(RecordAnnotation, m[1][1:-1]) # take off [ ]
                else:
                    do['action'] = 'CREATE'

            else: # select2 tags (custom input)
                do['new_val'] = value
                obj = None
                if attr_type == 'record-assertion':
                    obj = RecordAssertion.query.filter(RecordAssertion.record_id==obj_id, RecordAssertion.assertion_type_id==a_type.id).scalar()
                elif attr_type == 'unit-assertion':
                    obj = UnitAssertion.query.filter(UnitAssertion.unit_id==obj_id, UnitAssertion.assertion_type_id==a_type.id).scalar()
                elif attr_type == 'unit-annotation':
                    obj = UnitAnnotation.query.filter(UnitAnnotation.unit_id==obj_id, UnitAnnotation.annotation_type_id==a_type.id).scalar()
                elif attr_type == 'record-annotation':
                    obj = RecordAnnotation.query.filter(RecordAnnotation.record_id==obj_id, RecordAnnotation.annotation_type_id==a_type.id).scalar()

                if obj:
                    do['action'] = 'DIFF'
                    do['obj'] = obj
                else:
                    do['action'] = 'CREATE'
        else:
            obj = None
            if attr_type == 'record-assertion':
                obj = RecordAssertion.query.filter(RecordAssertion.record_id==obj_id, RecordAssertion.assertion_type_id==a_type.id).scalar()
            elif attr_type == 'unit-assertion':
                obj = UnitAssertion.query.filter(UnitAssertion.unit_id==obj_id, UnitAssertion.assertion_type_id==a_type.id).scalar()
            elif attr_type == 'unit-annotation':
                obj = UnitAnnotation.query.filter(UnitAnnotation.unit_id==obj_id, UnitAnnotation.annotation_type_id==a_type.id).scalar()
            elif attr_type == 'record-annotation':
                obj = RecordAnnotation.query.filter(RecordAnnotation.record_id==obj_id, RecordAnnotation.annotation_type_id==a_type.id).scalar()
            if obj:
                do['action'] = 'DELETE'
                do['obj'] = obj

        current_app.logger.debug(f'attr: {name}, do: {do}')

        # do it
        if do['action'] == 'DIFF':
            if do['obj'].value != do['new_val']:
                changes[name] = ['UPDATE', do['obj'].value, do['new_val']]
                do['obj'].value = do['new_val']
            # free-text (select2 tags) input carries no option_id, so a stale one
            # must be cleared: display paths render the option's text over value
            do['obj'].option_id = do['option_id'] or None

        elif do['action'] == 'CREATE':
            if attr_type == 'record-assertion':
                obj = RecordAssertion(record_id=obj_id, assertion_type_id=a_type.id, value=do['new_val'])
            elif attr_type == 'unit-assertion':
                obj = UnitAssertion(unit_id=obj_id, assertion_type_id=a_type.id, value=do['new_val'])
            elif attr_type == 'unit-annotation':
                obj = UnitAnnotation(unit_id=obj_id, annotation_type_id=a_type.id, value=do['new_val'])
            elif attr_type == 'record-annotation':
                obj = RecordAnnotation(record_id=obj_id, annotation_type_id=a_type.id, value=do['new_val'])

            do['obj'] = obj
            if do['option_id']:
                do['obj'].option_id = do['option_id']

            session.add(do['obj'])
            changes[name] = ['CREATE', do['new_val']]

        elif do['action'] == 'DELETE':
            changes[name] = ['DELETE', do['obj'].value]
            session.delete(do['obj'])

    #current_app.logger.debug(f'changes: {changes}')

    return changes

def _derived_from_unit(unit_id, collection):
    """The unit a new unit is branched from (record form `derived_from`), if
    it exists in the same site."""
    try:
        unit_id = int(unit_id)
    except (TypeError, ValueError):
        return None
    source = session.get(Unit, unit_id)
    if not source or not source.collection or source.collection.site_id != collection.site_id:
        return None
    return source


def put_entity_raw(record, payload, collection, uid, is_new=False):
    #print(payload, flush=True)
    if raw := payload.get('_raw'):
        data = record.source_data.copy()
        diff = {}

        for k, v in data.items():
            if 'extension__' in k:
                pass
            elif k == '__source':
                pass
            elif k == '__namecode':
                pass
            elif k not in raw:
                diff[k] = ['UPDATE', f'+{k}:{v}']
            elif v != raw[k]:
                diff[k] = ['UPDATE', f'{k}:{v} -> {raw[k]}']


        data.update(raw)
        record.source_data = data
        session.commit()

        if len(diff):
            hist = ModelHistory(
                tablename='record*',
                item_id=record.id,
                action = 'update',
                user_id=uid,
                changes=diff,
                remarks=payload.get('__changelog__', ''),
            )
            session.add(hist)
            session.commit()

    return {'message': 'ok'}

def put_entity(record, payload, collection, uid, is_new=False, unit_collection_id=None):
    related_logs = {}

    identification_payload = payload.pop('identifications', None)
    named_area_payload = payload.pop('named_areas', None)
    unit_payload = payload.pop('units', None)
    assertion_payload = payload.pop('assertions', None)
    annotation_payload = payload.pop('annotations', None)
    record_group_payload = payload.pop('record_groups', None)

    # extract GeologicalContext fields before updating Record
    geo_payload = {f: payload.pop(f) for f in RecordGeologicalContext.GEO_FIELDS if f in payload}

    record_payload = payload

    # update record
    record_changes = record.update_from_dict(record_payload)
    record_logs = inspect_model(record)

    if record_group_payload:
        record.record_groups = [session.get(RecordGroup, int(x)) for x in record_group_payload] # TODO: no log
    session.commit() # commit record

    # GeologicalContext child row
    if geo_payload:
        rgc = record.geological_context
        if rgc is None:
            rgc, _ = RecordGeologicalContext.create_from_dict({'record_id': record.id, **geo_payload})
            session.add(rgc)
        else:
            rgc.update_from_dict(geo_payload)
        session.commit()
    elif record.geological_context is not None:
        # all geo fields cleared — remove the child row
        session.delete(record.geological_context)
        session.commit()

    # named areas
    logs = {}
    via = payload.get('named_areas__via', '') #TODO
    custom_area_class_ids = [x.id for x in record.collection.site.get_custom_area_classes()]
    pv = record.get_named_area_map(custom_area_class_ids)

    updated_keys = []
    for name, selected in named_area_payload.items():
        if selected:
            new_val = int(selected)
            updated_keys.append(name)
            if name in pv:
                if pv[name].named_area_id != new_val:
                    #print('update r-n-a-m', pv[name].named_area_id, new_val, flush=True)
                    logs[name] = ['UPDATE', pv[name].named_area_id, new_val]
                    pv[name].named_area_id = new_val
            else:
                rel = RecordNamedAreaMap(record_id=record.id, named_area_id=new_val, via=via)
                #print('new r-n-a-m', rel, flush=True)
                logs[name] = ['CREATE', name, new_val]
                session.add(rel)

    should_delete = list(set(pv.keys()) - set(updated_keys))
    for key in should_delete:
        logs[name] = ['DELETE', key, pv[key].named_area_id]
        session.delete(pv[key])

    if len(logs):
        related_logs['named_areas'] = logs

    # assertion
    logs = set_attribute_values('record-assertion', collection.id, record.id, assertion_payload)
    if len(logs):
        related_logs['assertions'] = logs

    # annotation
    if annotation_payload:
        logs = set_attribute_values('record-annotation', collection.id, record.id, annotation_payload)
        if len(logs):
            related_logs['annotations'] = logs

    # identification
    logs = {}
    pv = {}
    update_ids = [int(x['id']) for x in identification_payload if x.get('id')]
    for i in record.identifications.all():
        pv[i.id] = i
        # delete id no exist now
        if i.id not in update_ids:
            logs[i.id] = ['DELETE Identification', i.to_dict()]
            session.delete(i)

    for data in identification_payload:
        iden = None
        iden_changes = None
        if exist_id := data.get('id'):
            iden = pv[int(exist_id)]
            changes = iden.update_from_dict(data)
            if len(changes):
                logs[iden.id] = inspect_model(iden)
        else:
            data['record_id'] = record.id
            iden, iden_changes = Identification.create_from_dict(data)
            create_logs = inspect_model(iden)
            session.add(iden)
            session.commit()

            logs[iden.id] = ['CREATE Identification', create_logs]

    if len(logs):
        related_logs['identifications'] = logs

    # unit
    logs = {}
    pv = {}
    # for check update or delete old values
    update_ids = [int(x['id']) for _, x in unit_payload.items() if x.get('id')]

    for unit in record.units:
        pv[unit.id] = unit
        if unit.id not in update_ids:
            logs[unit.id] = ['DELETE unit', unit.to_dict()]
            session.delete(unit)

    assertion_types = collection.get_options('assertion_types')
    assertion_type_map = {x.name: x for x in assertion_types}
    annotation_types = collection.get_options('annotation_types')
    annotation_type_map = {x.name: x for x in annotation_types}

    for _, data in unit_payload.items():
        unit = None
        unit_changes = None
        unit_assertion_payload = data.pop('assertions')
        unit_annotation_payload = data.pop('annotations')
        # only read for a new unit: the branch button's source unit
        derived_from = data.pop('derived_from', None)
        create_logs = None
        if exist_id := data.get('id'):
            unit = pv[int(exist_id)]
            changes = unit.update_from_dict(data)
            current_app.logger.debug(f'unit <{unit.id}>changes) {changes}')
            if len(changes):
                logs[unit.id] = inspect_model(unit)
        else:
            data['record_id'] = record.id
            # the caller may file new units elsewhere (admin.new_unit_collection_id)
            data['collection_id'] = unit_collection_id or collection.id
            unit, unit_changes = Unit.create_from_dict(data)
            if source := _derived_from_unit(derived_from, collection):
                unit.relationships.append(UnitRelationship(
                    related_unit_id=source.id,
                    relationship_of_resource=UnitRelationship.DERIVED_FROM,
                ))
            create_logs = inspect_model(unit)
            session.add(unit)
            session.commit()

            # Auto-assign ARK ID if configured
            if collection.site and collection.site.get_settings('admin.unit.auto-guid'):
                mint_ark_id(collection.site, unit)

        # unit assertions & annotations
        ext_logs = {
            'assertions': None,
            'annotations': None,
        }
        if unit_assertion_payload:
            ch = set_attribute_values('unit-assertion', collection.id, unit.id, unit_assertion_payload)
            if ch:
                ext_logs['assertions'] = ch
        if unit_annotation_payload:
            ch = set_attribute_values('unit-annotation', collection.id, unit.id, unit_annotation_payload)
            if ch:
                ext_logs['annotations'] = ch

        if create_logs:
            for k, v in ext_logs.items():
                if v:
                    if unit.id not in logs:
                        logs[unit.id] = {}
                    create_logs.update({k: v})
            logs[unit.id] = ['CREATE unit', create_logs]
        else:
            for k, v in ext_logs.items():
                if v:
                    if unit.id not in logs:
                        logs[unit.id] = {}
                    logs[unit.id].update({k: v})


        # TODO, rfid寫死
        if tag_id := data.get('tracking_tags__rfid'):
            if tag := session.get(TrackingTag, tag_id):
                if not tag.unit_id:
                    tag.unit_id = unit.id

                if exist_tag := TrackingTag.query.filter(TrackingTag.unit_id==unit.id, TrackingTag.tag_type=='rfid').first():
                    exist_tag.unit_id = None

                session.commit() # commit tracking_tags changes

        if len(logs):
            related_logs['units'] = logs

    if raw_data := payload.get('_raw'):
        raw = {}
        for k, v in raw_data.items():
            if k in record.source_data:
                if record.source_data[k] != v:
                    raw[k] = v
            elif v != '':
                raw[k] = v
        #record.source_data.update(raw)
        modify['source_data'] = raw


    record.update_proxy()

    # save changes
    all_logs = record_logs
    if len(related_logs):
        all_logs['__relate__'] = related_logs
    current_app.logger.debug(f'[put_entity] {all_logs}')
    if len(all_logs):
        hist = ModelHistory(
            tablename='record*',
            item_id=record.id,
            action = 'create' if is_new else 'update',
            user_id=uid,
            changes=all_logs,
            remarks=payload.get('__changelog__', ''),

        )
        session.add(hist)
        session.commit()
    return {'message': 'ok'}

def mint_ark_id(site, unit):
    """Mint an ARK identifier via pid.biodiv.tw and assign it to unit.guid.

    Returns the full ARK string (e.g. 'https://n2t.net/ark:/18474/b2x7k9m2p')
    or None if minting is not configured or fails.

    This function is intentionally fault-tolerant: unit creation must succeed
    even if the ARK service is down.
    """
    auto_guid = site.get_settings('admin.unit.auto-guid')
    if not auto_guid:
        return None

    ark_config = auto_guid.get('ark')
    if not ark_config:
        return None

    api_url = ark_config.get('api_url')
    api_key = ark_config.get('api_key')
    naan = ark_config.get('naan')
    shoulder = ark_config.get('shoulder')

    if not api_url or not api_key:
        current_app.logger.warning('ARK minting skipped: api_url or api_key not configured')
        return None

    # Build the target URL from frontend.specimens.url template
    org_code = ''
    if unit.collection and unit.collection.organization:
        org_code = unit.collection.organization.code or ''

    url_template = site.get_settings('frontend.specimens.url') or '{unit_id}'
    record_key = url_template.format(
        org_code=org_code,
        catalog_number=strip_catalog_zeros(unit.catalog_number or ''),
        unit_id=unit.id,
        ark='',  # not yet minted at this point
    )
    target_url = f'https://{site.host}/specimens/{record_key}'
    what = f'specimen {record_key}' if record_key else f'specimen unit {unit.id}'
    who = org_code or site.name.upper()

    payload = {
        'naan': naan,
        'shoulder': shoulder,
        'url': target_url,
        'who': who,
        'what': what,
    }

    try:
        resp = requests.post(
            api_url,
            json=payload,
            headers={
                'X-API-Key': api_key,
                'Content-Type': 'application/json',
            },
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()

        ark_identifier = result.get('ark', '')  # e.g. 'ark:/18474/b2x7k9m2p'
        if not ark_identifier:
            current_app.logger.error(f'ARK mint response missing "ark" field: {result}')
            return None

        full_ark = f'https://n2t.net/{ark_identifier}'

        # Set unit.guid
        unit.guid = full_ark
        session.commit()

        current_app.logger.info(f'ARK minted for unit {unit.id}: {full_ark}')
        return full_ark

    except requests.exceptions.RequestException as e:
        current_app.logger.error(f'ARK minting failed for unit {unit.id}: {e}')
        return None
    except (KeyError, ValueError) as e:
        current_app.logger.error(f'ARK mint response parse error for unit {unit.id}: {e}')
        return None


def _catalog_number_match(value):
    """SQL filter for matching catalog_number with leading-zero tolerance.

    URLs strip leading zeros from numeric catalog_numbers, so '61016' in a
    URL must still resolve to a row stored as '061016'. For all-digit input
    with at least one nonzero digit we compare ltrim'd column to stripped
    input; otherwise exact match (avoids '0000' matching empty rows).
    """
    if value and value.isdigit():
        stripped = value.lstrip('0')
        if stripped:
            return func.ltrim(Unit.catalog_number, '0') == stripped
    return Unit.catalog_number == value


def _parse_record_key(url_template, record_key):
    """Reverse-parse a record_key using the site's url_template.

    Given a template like '{org_code}:{catalog_number}' and a key like
    'HAST:12345', extracts {'org_code': 'HAST', 'catalog_number': '12345'}.

    Returns dict of extracted variables, or None if the key doesn't match.
    """
    # Find all {placeholder} names in order
    placeholders = re.findall(r'\{(\w+)\}', url_template)
    if not placeholders:
        return None

    # Build a regex from the template: replace each {name} with a named group
    # Escape literal characters between placeholders
    pattern = url_template
    for name in placeholders:
        pattern = pattern.replace('{' + name + '}', f'(?P<{name}>.+?)')
    # Make the last group greedy so it captures the rest
    pattern = pattern[:pattern.rfind('.+?')] + '.+)'
    pattern = f'^{pattern}$'

    if m := re.match(pattern, record_key):
        return m.groupdict()
    return None


def get_specimen(record_key, collection_ids=None):
    data = {
        'type': 'unit',
        'entity': None,
        'info': {},
        'specimen': {},
    }
    if collection_ids is None:
        collection_ids = []

    unit_query = Unit.query.filter(Unit.pub_status == 'P')
    if collection_ids:
        unit_query = unit_query.filter(Unit.collection_id.in_(collection_ids))

    # 1. ARK identifier lookup: ark:/<naan>/<identifier>
    if 'ark:/' in record_key:
        parts = record_key.replace('ark:/', '').split('/', 1)
        if len(parts) == 2:
            naan, identifier = parts
            if ArkNaan.query.filter(ArkNaan.naan == int(naan)).first():
                guid = f'https://n2t.net/ark:/{naan}/{identifier}'
                if unit := unit_query.filter(Unit.guid == guid).first():
                    data['entity'] = unit

    # 2. Site url_template-based lookup
    if not data['entity']:
        if site := get_current_site(request):
            if url_template := site.get_settings('frontend.specimens.url'):
                parsed = _parse_record_key(url_template, record_key)
                # an empty catalog number ('HAST:') would match any unit
                # stored with catalog_number ''
                if parsed and parsed.get('catalog_number'):
                    q = unit_query.filter(_catalog_number_match(parsed['catalog_number']))
                    if 'org_code' in parsed:
                        q = q.join(Unit.collection).join(
                            Collection.organization
                        ).filter(
                            Organization.code == parsed['org_code']
                        )
                    data['entity'] = q.first()

    # 3. Fallback: colon-separated org_code:catalog_number
    if not data['entity'] and ':' in record_key:
        parts = record_key.split(':', 1)
        if len(parts) == 2 and parts[1]:
            data['entity'] = unit_query.filter(
                _catalog_number_match(parts[1])
            ).first()

    # 4. Fallback: numeric unit ID
    if not data['entity'] and ':' not in record_key and 'ark:/' not in record_key:
        try:
            id_ = int(record_key)
            # unit_query, not session.get: only published units of this site
            data['entity'] = unit_query.filter(Unit.id == id_).first()
        except ValueError:
            pass

    if not data['entity']:
        return abort(404)

    unit = data['entity']
    data['info'] = unit.record.get_info()
    data['specimen'] = unit.get_data()

    if site := get_current_site(request):
        if conf := site.get_settings('frontend.taxon.reference'):
            data['info']['taxon']['reference'] = get_taxon_reference(
                unit.record.taxon, conf)

    return data


def get_taxon_reference(taxon, conf):
    '''The record's taxon as interpreted by a reference tree (e.g. TaiCOL),
    with its full lineage -- like GBIF's "Taxonomic interpretation".

    conf: site setting `frontend.taxon.reference`
        {"tree_id": 2, "prefer_kingdoms": ["Plantae", "Fungi"]}
    '''
    from app.models.taxon import TaxonTree, parse_scientific_name

    if not taxon or not (tree_id := conf.get('tree_id')):
        return None
    # stored match (incl. synonyms / curator fixes), else the live name match
    ref, match_type = Taxon.get_reference_matches(
        [taxon], tree_id, prefer_kingdoms=conf.get('prefer_kingdoms')).get(taxon.id, (None, ''))
    if not ref:
        return None
    tree = session.get(TaxonTree, tree_id)
    parents = ref.get_parents()
    if not parents and ref.rank in ('subspecies', 'variety', 'form'):
        # infraspecific taxa may be unlinked in the closure table (TaiCOL
        # import links major ranks only): borrow the species' lineage
        _, binomial, _ = parse_scientific_name(ref.canonical_name or ref.full_scientific_name)
        if binomial and (sp := Taxon.query.filter(
                Taxon.tree_id == tree_id, Taxon.canonical_name == binomial,
                Taxon.rank == 'species').first()):
            parents = sp.get_parents() + [sp]
    lineage = [{'rank': x.rank, 'name': x.canonical_name or x.full_scientific_name,
                'common': x.common_name or ''}
               for x in parents + [ref]]
    # 'TaiCOL260224' -> source 'TaiCOL', version '260224'
    tree_name = tree.name if tree else ''
    m = re.match(r'^(.*?)[\s\-_]*(\d+)$', tree_name)
    return {
        'tree': tree_name,
        'source': m.group(1) if m else tree_name,
        'version': m.group(2) if m else '',
        'is_external': bool(tree and tree.is_external),
        'match_type': match_type,
        'full': ref.full_scientific_name,
        'canonical': ref.canonical_name or ref.full_scientific_name,
        'author': ref.author or '',
        'common': (ref.common_name or '').split('|')[0],  # TaiCOL: 'primary|alt,alt'
        'rank': ref.rank,
        'source_id': ref.source_id or '',
        'is_accepted': bool(ref.is_accepted),
        'lineage': lineage,
    }


def site_taxon_tree_ids(site):
    '''Sorted distinct taxon_tree ids the site's collections map to (collection_taxon_map).'''
    ids = [c.id for c in site.collections]
    if not ids:
        return []
    return sorted(session.execute(
        select(CollectionTaxonMap.taxon_tree_id).where(CollectionTaxonMap.collection_id.in_(ids))
        .distinct()).scalars())


SPECIES_COUNTS_EXPIRE = 86400  # 1 day


def public_specimen_conditions(collection_ids):
    '''The specimens the public search (/data, make_specimen_query) lists:
    published, with a catalog number (no catalog number = no specimen page),
    scoped by the record's collection. Species-tab counts use the same
    conditions so a taxon's count equals its "view all" search total.'''
    return [Unit.pub_status == 'P', Unit.catalog_number != '',
            Record.collection_id.in_(collection_ids)]


def get_taxon_unit_counts(site, tree_id):
    '''Published specimens per taxon of a site's species tree.

    Returns (total, direct): {taxon_id: units on the taxon or any
    descendant}, {taxon_id: units identified to the taxon itself}. One
    closure-table query, cached per site for a
    day: the species tab reads it on every tree expand.'''
    key = f'species-counts:v2:{site.id}:{tree_id}'
    if (x := get_cache(key)) is not None:
        return x
    base = (select(Record.proxy_taxon_id, func.count(Unit.id).label('n'))
            .join(Unit, Unit.record_id == Record.id)
            .join(Taxon, Taxon.id == Record.proxy_taxon_id)
            .where(*public_specimen_conditions(site.collection_ids), Taxon.tree_id == tree_id)
            .group_by(Record.proxy_taxon_id)).subquery()
    direct = {tid: n for tid, n in session.execute(select(base.c.proxy_taxon_id, base.c.n))}
    # descendants via the closure table (depth > 0), plus the taxon's own units:
    # not every taxon has its depth-0 self row
    total = {tid: int(n) for tid, n in session.execute(
        select(TaxonRelation.parent_id, func.sum(base.c.n))
        .join(base, base.c.proxy_taxon_id == TaxonRelation.child_id)
        .where(TaxonRelation.depth > 0)
        .group_by(TaxonRelation.parent_id))}
    for tid, n in direct.items():
        total[tid] = total.get(tid, 0) + n
    set_cache(key, (total, direct), SPECIES_COUNTS_EXPIRE)
    return total, direct


def get_or_set_type_specimens(collection_ids):
    CACHE_KEY = 'type-stat'
    CACHE_EXPIRE = 86400 # 1 day: 60 * 60 * 24
    unit_stats = None

    if x := get_cache(CACHE_KEY):
        unit_stats = x
    else:
        rows = Unit.query.filter(Unit.type_status != '', Unit.pub_status=='P', Unit.type_is_published==True, Unit.collection_id.in_(collection_ids)).all()
        stats = { x[0]: 0 for x in Unit.TYPE_STATUS_OPTIONS }
        units = []
        for u in rows:
            if u.type_status and u.type_status in stats:
                stats[u.type_status] += 1
                family_name = ''
                if t := u.record.taxon:
                    parents = t.get_higher_taxon()
                    for p in parents:
                        if p.rank == 'family':
                            family_name = p.full_scientific_name
                # prevent lazy loading
                units.append({
                    'family': family_name,
                    'scientific_name': u.record.proxy_taxon_scientific_name,
                    'common_name': u.record.proxy_taxon_common_name,
                    'type_reference_link': u.type_reference_link,
                    'type_reference': u.type_reference,
                    'catalog_number': u.catalog_number,
                    'type_status': u.type_status
                })
                units = sorted(units, key=lambda x: (x['family'], x['scientific_name']))
                unit_stats = {'units': units, 'stats': stats}
                set_cache(CACHE_KEY, unit_stats, CACHE_EXPIRE)

    return unit_stats

def get_current_site(request):
    if request and request.headers:
        if host := request.headers.get('Host'):
            if site := Site.find_by_host(host):
                return site
    return None

def get_assertion_display(rules, assertion_map):
    results = []
    if rules['_v'] == '0.1':
        for rule in rules['rules']:
            sentences = []
            result = ''

            for idx, text in enumerate(rule['context']):
                if isinstance(text, str) and assertion_map.get(text):
                    sentences.append(assertion_map[text])
                elif isinstance(text, list):
                    parts = []
                    for t in text:
                        if val := assertion_map.get(t):
                            parts.append(val)

                    if effect := rule.get('effect'):
                        sn = str(idx + 1)
                        if sn in effect:
                            if concat2 := effect[sn].get('concat'):
                                if parts:
                                    sentence = concat2.join(parts)
                                    sentences.append(sentence)


            if concat := rule.get('concat'):
                result = concat.join(sentences)

            if result:
                if cap := rule.get('cap'):
                    result = result.capitalize()
                if end := rule.get('end'):
                    # if already has end, ignore action
                    if result[-1] != end:
                        result = f'{result}{end}'

            if result:
                results.append(result)
        # end of v0.1

    return results

def get_entity_for_print(entity_id):
    unit = None
    record = None
    entity = {
        'type': 'unit',
        'record': None,
        'unit': None,
        'entity_id': entity_id,
        # nothing prints when the site carries no assertionDisplayRules
        'assertion_display_list': [],
    }

    entity_type = entity_id[0]
    item_id = entity_id[1:]

    assertion_map = {}
    if entity_type == 'u':
        if unit := session.get(Unit, item_id):
            for a in unit.record.assertions:
                assertion_map[a.assertion_type.name] = a.value
            for a in unit.assertions:
                assertion_map[a.assertion_type.name] = a.value

            entity.update({
                'unit': unit,
                'record': unit.record,
                'info': unit.record.get_info(),
            })
        else:
            return None

    elif entity_type == 'r':
        if record := session.get(Record, entity_id[1:]):
            for a in record.assertions:
                assertion_map[a.assertion_type.name] = a.value

            # See get_entity(): an entry stored as 'r<id>' before the record had a
            # unit still points at the record. Print it as the unit it now has,
            # otherwise the "type": "unit" display rule (life-form, flower,
            # flower-color...) finds an empty map and the whole sentence is lost.
            if len(record.units) == 1:
                unit = record.units[0]
                for a in unit.assertions:
                    assertion_map[a.assertion_type.name] = a.value

                entity.update({
                    'unit': unit,
                    'record': record,
                    'info': record.get_info(),
                })
            else:
                entity.update({
                    'type': 'record',
                    'record': record,
                    'info': record.get_info(),
                })
        else:
            return None

    if site := get_current_site(request):
        if rules := site.get_settings('assertionDisplayRules'):
            alist = get_assertion_display(rules, assertion_map)
            entity.update({
                'assertion_display_list': alist,
            })
    return entity

def get_record_values(record):
    data = {
        'id': record.id,
        #'collect_date': record.collect_date.strftime('%Y-%m-%d') if record.collect_date else '',
        'collector': record.collector.to_dict() if record.collector else '',
        'identifications': [x.to_dict() for x in record.identifications.order_by(desc(Identification.sequence)).all()],
        #'proxy_unit_catalog_numbers': record.proxy_unit_catalog_numbers,
        #'proxy_taxon_text': record.proxy_taxon_text,
        #'proxy_taxon_id': record.proxy_taxon_id,
        #'proxy_taxon': taxon.to_dict() if taxon else None,
        'assertions': {},
        'units': [x.to_dict() for x in Unit.query.filter(Unit.record_id==record.id).order_by(desc(Unit.id))],
        'named_areas': {},
        'groups': [],
        'source_data': record.source_data,
        }
    #if record.project_id:
    #    data['project'] = record.project_id
    collection_id = record.collection_id
    for i in record.record_groups:
        if i.collection_id == collection_id:
            data['groups'].append({
                'id': i.id,
                'name': i.name,
                'category': i.category,
            })

    for i in record.get_editable_fields(['date']):
        if x := getattr(record, i):
            data[i] = x.strftime('%Y-%m-%d')
    for i in record.get_editable_fields(['int', 'str', 'decimal']):
        x = getattr(record, i)
        data[i] = x or ''

    # GeologicalContext from child table
    if rgc := record.geological_context:
        for f in RecordGeologicalContext.GEO_FIELDS:
            data[f] = getattr(rgc, f) or ''

    for i in record.assertions:
        data['assertions'][i.assertion_type.name] = {
            'id': i.id,
            'value': i.value,
            'option_id': i.option_id,
        }

    data['annotations'] = {}
    for i in record.annotations:
        data['annotations'][i.annotation_type.name] = {
            'id': i.id,
            'value': i.value,
        }

    for x in record.named_area_maps:
        if x.named_area.area_class_id not in [1, 2, 3, 4]: #FIXME
            data['named_areas'][x.named_area.area_class.name] = x.named_area.to_dict()

    #data['named_areas__legacy'] = [x.to_dict() for x in record.get_named_area_list('legacy')]

    histories = ModelHistory.query.filter(ModelHistory.tablename=='record*', ModelHistory.item_id==str(record.id)).order_by(desc(ModelHistory.created)).all()
    data['__histories__'] = [{
        'id': x.id,
        'changes': x.changes,
        'action': x.action,
        'created': x.created.strftime('%Y-%m-%d %H:%M:%S') if x.created else '',
        'user': {
            'username': x.user.username if x.user else '',
            'uid': x.user_id,
        },
        'remarks': x.remarks,
    } for x in histories]

    if data_type := record.collection.site.get_settings('data-type'):
        if data_type == 'raw':
            data['raw_data'] = record.source_data

    return data


def update_editable(obj, data):
    modify = {}
    # print(data, flush=True)
    for k, v in data.items():
        key = k
        value = '__N/A__'
        if k in obj.get_editable_fields(['str']):
            v1 = getattr(obj, k) or ''
            v2 = str(v) or ''
            if v1 != v2:
                value = v2
        elif k in obj.get_editable_fields(['decimal']):
            v1 = getattr(obj, k) or None
            v2 = Decimal(v) if v else None
            if v1 != v2:
                value = v2
        elif k in obj.get_editable_fields(['int']):
            v1 = getattr(obj, k) or 0
            v2 = int(v) if v else 0
            if v1 != v2:
                value = v2
        elif k in obj.get_editable_fields(['date']):
            v1 = getattr(obj, k)
            v1 = v1.strftime('%Y-%m-%d') if v1 else None
            v2 = v or None
            if v1 != v2:
                value = v2
        if value != '__N/A__':
            modify[k] = value
            setattr(obj, value)
    return modify


def inspect_model(model):
    '''via: https://stackoverflow.com/a/56351576/644070
    '''
    changes = {}
    state = inspect(model)
    for attr in state.attrs:
        hist = state.get_history(attr.key, True)
        # print(hist, flush=True)
        if not hist.has_changes():
            continue

        old_value = hist.deleted[0] if hist.deleted else None
        new_value = hist.added[0] if hist.added else None
        #self.changes[attr.key] = [old_value, new_value]
        changes[attr.key] = f'{old_value}=>{new_value}'

    return changes

def update_record_proxy_taxon(record):
    print(record.identifications, flush=True)


def get_entity(entity_key):
    entity_type = entity_key[0]
    entity_id = entity_key[1:]

    unit = None
    record = None
    if entity_type == 'u':
        unit = session.get(Unit, entity_id)
        if unit:
            record = unit.record
    elif entity_type == 'r':
        record = session.get(Record, entity_id)
        # A list entry keeps the key it was stored with. A record added before it
        # had any unit stays 'r<id>' even after a unit is created for it, so
        # resolve the unit now: without it the entry renders with no catalog
        # number and no unit assertions. Several units cannot be told apart here.
        if record and len(record.units) == 1:
            unit = record.units[0]

    return record, unit

def get_all_admin_options(collection):
    record_group_list = RecordGroup.query.filter(RecordGroup.collection_id==collection.id)
    record_groups = [{'id': x.id, 'text': x.name, 'category': x.category} for x in record_group_list]
    sub_collections = Collection.query.filter(Collection.parent_id==collection.id).all()
    #print(sub_collections, flush=True) # TODO
    data = {
        'project_list': [],
        'person_list': [],
        'record_groups': record_groups,
        'assertion_type_unit_list': [],
        'assertion_type_record_list': [],
        'annotation_type_unit_list': [],
        'annotation_type_multimedia_object_list': [],
        'annotation_type_record_list': [],
        'unit_basis_of_record': [[x, x] for x in Unit.BASIS_OF_RECORD_OPTIONS],
        'transaction_type': Transaction.EXCHANGE_TYPE_CHOICES,
        'unit_pub_status': Unit.PUB_STATUS_OPTIONS,
        'unit_disposition': [[x, x] for x in Unit.DISPOSITION_OPTIONS],
        'unit_preparation_type': [[k, v] for k, v in Unit.PREPARATION_TYPE_MAP.items()],
        'unit_kind_of_unit': [[k, v] for k, v in Unit.KIND_OF_UNIT_MAP.items()],
        'unit_acquisition_type': Unit.ACQUISITION_TYPE_OPTIONS,
        'unit_type_status': Unit.TYPE_STATUS_OPTIONS,
        'geo_geochronologic_options': (
            RecordGeologicalContext.EON_OPTIONS +
            RecordGeologicalContext.ERA_OPTIONS +
            RecordGeologicalContext.PERIOD_OPTIONS +
            RecordGeologicalContext.EPOCH_OPTIONS +
            RecordGeologicalContext.AGE_OPTIONS
        ),
        'geo_geochronologic_prefix_options': RecordGeologicalContext.GEOCHRONOLOGIC_PREFIX_OPTIONS,
        'collection': {
            'name': collection.name,
            'label': collection.label,
        },
        '_record_fields': Record.get_editable_fields(['date', 'int', 'str', 'decimal']),
        '_identification_fields': Identification.get_editable_fields(['date', 'int', 'str']),
        '_unit_fields': Unit.get_editable_fields(),
        'sub_collection_attributes': {},
    }

    if x := collection.site.get_settings(f'admin.record-form.collection.{collection.name}.default'):
        data['collection']['defaults'] = x

    # Query persons: filter by person_group if configured, else all
    people = []
    if group_id := collection.site.get_settings('admin.person_group_id'):
        people = Person.query.join(
            person_group_map,
            Person.id == person_group_map.c.person_id
        ).filter(
            person_group_map.c.group_id == int(group_id)
        ).all()

    if not people:
        people = Person.query.all()

    for i in people:
        data['person_list'].append({
            'id': i.id,
            'full_name': i.full_name,
            'full_name_en': i.full_name_en,
            'is_collector': i.is_collector,
            'is_identifier': i.is_identifier,
            'display_name': i.display_name,
        })

    a_types = collection.get_options('assertion_types')
    for i in a_types:
        tmp = {
            'id': i.id,
            'label': i.label,
            'name': i.name,
            'sort': i.sort,
            'input_type': i.input_type,
        }
        if i.input_type in ['select', 'free']:
            tmp['options'] = [{
                'id': x.id,
                'value': x.value,
                'description': x.description,
                'display_name': x.display_text,
            } for x in i.options]
        data[f'assertion_type_{i.target}_list'].append(tmp)

    a_types = collection.get_options('annotation_types')
    for i in a_types:
        tmp = {
            'id': i.id,
            'label': i.label,
            'name': i.name,
            'sort': i.sort,
            'input_type': i.input_type,
        }
        if i.input_type == 'select':
            tmp['options'] = i.data['options']

        data[f'annotation_type_{i.target}_list'].append(tmp)

    data['named_areas'] = {}

    ac_list = []
    query = AreaClass.query.filter(AreaClass.collection_id==collection.id)
    if collection.id == 1: # FIXME, still keep old data mapping
        ac_list = AreaClass.query.filter(AreaClass.id > 4, AreaClass.id < 7).all()

    ac = session.get(AreaClass, 7) # default
    data['named_areas'][ac.name] = {
        'label': ac.label,
        'options': [x.to_dict() for x in ac.named_area]
    }
    for ac in ac_list:
        data['named_areas'][ac.name] = {
            'label': ac.label,
            'options': [x.to_dict() for x in ac.named_area]
        }

    # raw data-type
    site = get_current_site(request)
    if settings := site.get_settings():
        if data_type := settings.get('data-type'):
            if data_type == 'raw':
                data['_raw'] = {
                    'form': settings[f'admin.record-form.collection.{collection.name}.field-layout'],
                    'fields': settings.get('fields', []),
                }

    return data
