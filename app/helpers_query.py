import re

from sqlalchemy import (
    select,
    func,
    text,
    desc,
    cast,
    between,
    Integer,
    BigInteger,
    LargeBinary,
    extract,
    or_,
    inspect,
    join,
    exists,
)
from sqlalchemy.orm import (
    aliased,
)
from flask import abort
from app.database import session

from app.models.collection import (
    Record,
    Unit,
    Person,
    RecordAnnotation,
    RecordNamedAreaMap,
    RecordGroup,
    RecordGroupMap,
    VolunteerTask,
)
from app.models.taxon import (
    Taxon,
)
from app.models.gazetter import (
    Country,
    NamedArea,
)

def serialize_specimen_row(row, custom_area_class_ids=None, include_source_data=False):
    '''Serialize a (Unit, Record) result row into a JSON-ready dict.

    Shared by the legacy `/api/v1/search` handler and the public record API
    so both endpoints emit an identical record shape. Returns None for rows
    without a Record (which the callers skip).
    '''
    custom_area_class_ids = custom_area_class_ids or []
    unit = row[0]
    record = row[1]
    if not record:
        return None

    t = None
    if taxon_id := record.proxy_taxon_id:
        t = session.get(Taxon, taxon_id)

    image_url = ''
    try:
        image_url = unit.get_cover_image()
    except:
        pass

    taxon_text = record.proxy_taxon_scientific_name
    if record.proxy_taxon_common_name:
        taxon_text = f'{record.proxy_taxon_scientific_name} ({record.proxy_taxon_common_name})'

    named_areas = []
    for k, v in record.get_named_area_map(custom_area_class_ids).items():
        named_areas.append(v.named_area.to_dict())

    d = {
        'unit_id': unit.id if unit else '',
        'record_id': record.id,
        'record_key': f'u{unit.id}' if unit else f'c{record.id}',
        'catalog_number': unit.catalog_number if unit else '',
        'image_url': image_url,
        'field_number': record.field_number,
        'collector': record.collector.to_dict() if record.collector else '',
        'collector_text': record.verbatim_collector or '',
        'collect_date': record.collect_date.strftime('%Y-%m-%d') if record.collect_date else '',
        'taxon': t.to_dict() if t else {},
        'taxon_text': taxon_text,
        'named_areas': named_areas,
        'locality_text': record.locality_text,
        'altitude': record.altitude,
        'altitude2': record.altitude2,
        'longitude_decimal': record.longitude_decimal,
        'latitude_decimal': record.latitude_decimal,
        'type_status': unit.type_status if unit and (unit.type_status and unit.pub_status=='P' and unit.type_is_published is True) else '',
    }

    d['link'] = unit.get_link()

    if include_source_data:
        d['source_data'] = record.source_data

    return d

def field_number_condition(value, value2=None):
    """Match field_number: digits use field_number_int, anything else
    (e.g. LD001, 18207-a) matches the text, so no string reaches the
    integer column (that raised a DB error -> 500)."""
    value = str(value).strip()
    value2 = str(value2).strip() if value2 else ''
    if value2:
        if value.isdigit() and value2.isdigit():
            return Record.field_number_int.between(int(value), int(value2))
        return Record.field_number.between(value, value2)
    if value.isdigit():
        return Record.field_number_int == int(value)
    return Record.field_number.ilike(value.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_'))


def make_specimen_query(filtr, auth):
    '''
    filter data
    '''
    # TODO：
    # 處理異體字: 台/臺
    # basic stmt

    if sd := filtr.get('customFields'):
        if sd.get('annotate'):
            fields = []
            if count_fields := sd['annotate'].get('values'):
                fields = [Record.source_data[x] for x in count_fields]

            if sd['annotate'].get('aggregate'):
                stmt = select(
                    func.count("*"),
                    *fields,
                )
            else:
                stmt = select(
                    *fields,
                )

        else:
            stmt = select(Unit, Record)

        stmt = stmt.join(Unit, Unit.record_id==Record.id) # prevent cartesian product
        #stmt = stmt.where(Unit.collection_id.in_(available_collection_idsㄥㄥ))
        stmt = stmt.where(Record.collection_id.in_(auth['collection_id']))

        if q := sd.get('q', ''):
            many_or = or_()
            for field in sd['fields']:
                many_or = or_(many_or, Record.source_data[field].astext.ilike(f'%{q}%'))
            stmt = stmt.where(many_or)

        if ft := sd.get('filters'):
            for k, v in ft.items():
                if v == '__NOT_NULL__':
                    stmt = stmt.where(
                        Record.source_data[k].astext != ''
                    )
                else:
                    stmt = stmt.where(
                        Record.source_data[k].astext == v
                    )

        return stmt

    stmt = select(Unit, Record) \
        .join(Unit, Unit.record_id==Record.id) \
        .join(Person, Record.collector_id==Person.id, isouter=True)

    stmt = stmt.where(Unit.pub_status=='P')
    if record_group_id := filtr.get('record_group_id'):
        # a record group (e.g. a field-collection batch) lists its units even
        # before they get a 館號; they link to /specimens/<unit_id>
        try:
            record_group_id = int(record_group_id)
        except (TypeError, ValueError):
            abort(400)
        stmt = stmt.where(exists().where(
            RecordGroupMap.record_id == Record.id,
            RecordGroupMap.group_id == record_group_id,
        ))
    else:
        stmt = stmt.where(Unit.catalog_number!='') # 有 unit, 但沒有館號
    #print(auth)
    stmt = stmt.where(Record.collection_id.in_(auth['collection_id']))
    # filter
    if q := filtr.get('q'):
        stmt = stmt.where(or_(Unit.catalog_number.ilike(f'%{q}%'),
                              Record.field_number.ilike(f'%{q}%'),
                              Person.full_name.ilike(f'%{q}%'),
                              Person.full_name_en.ilike(f'%{q}%'),
                              Record.proxy_taxon_scientific_name.ilike(f'%{q}%'),
                              Record.proxy_taxon_common_name.ilike(f'%{q}%'),
                             ))

    # named_area_ids = []
    # results = session.query(NamedArea).with_entities(NamedArea.id).where(NamedArea.name.ilike(f'%{q}%') | NamedArea.name_en.ilike(f'%{q}%')).all()
    # for i in results:
    #     named_area_ids.append(i[0])

    if value := filtr.get('unit_id'):
        stmt = stmt.where(Unit.id == value)

    if taxon_id := filtr.get('taxon_id'):
        taxa_ids = []
        if isinstance(taxon_id, list):
            for x in taxon_id:
                if t := session.get(Taxon, x):
                    taxa_ids += [x.id for x in t.get_children()]
        else:
            if t := session.get(Taxon, taxon_id):
                taxa_ids = [x.id for x in t.get_children()]

        # filter with child taxa
        stmt = stmt.where(Record.proxy_taxon_id.in_(taxa_ids))

    if taxon_name := filtr.get('taxon_name'):
        stmt = stmt.where(Record.proxy_taxon_scientific_name.ilike(f'%{taxon_name}%') | Record.proxy_taxon_common_name.ilike(f'%{taxon_name}%'))
    if value := filtr.get('collector_id'):
        stmt = stmt.where(Record.collector_id==value)
    #if value := filtr.get('collector_name'):
    #    stmt = stmt.where(Person.full_name.ilike(f'{value}%'))
    if value := filtr.get('field_number'):
        if '--' in value:
            # DEPRECATED
            vs = value.split('--')
            value1 = vs[0]
            value2 = vs[1]
            stmt = stmt.where(cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)>=int(value1), cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)<=int(value2), Record.field_number.regexp_replace('[^0-9]+', '', flags='g') != '')
            #print(stmt, '---', flush=True)
        else:
            #stmt = stmt.where(Record.field_number==value)
            #stmt = stmt.where(cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), Integer)==value)
            stmt = stmt.where(field_number_condition(value, filtr.get('field_number2')))

    if value := filtr.get('collect_date'):
        if '--' in value:
            vs = value.split('--')
            value1 = vs[0]
            value2 = vs[1]
            stmt = stmt.where(Record.collect_date>=value1, Record.collect_date<=value2)
        else:
            if m := re.search(r'([0-9]{4})-([0-9]{4})', value):
                stmt = stmt.where(Record.collect_date >= f'{m.group(1)}-01-01').where(Record.collect_date <= f'{m.group(2)}-01-01')
            else:
                if value2 := filtr.get('collect_date2'):
                    stmt = stmt.where(Record.collect_date >= value, Record.collect_date <= value2)
                else:
                    stmt = stmt.where(Record.collect_date==value)

    if value := filtr.get('collect_month'):
        stmt = stmt.where(
            (extract('month', Record.collect_date) == value) |
            (Record.collect_date_month == int(value))
        )

    # locality
    if value := filtr.get('continent'):
        ids = Country.get_named_area_ids_from_continent(value.capitalize())
        exists_stmt = (
            select(RecordNamedAreaMap).
            where(Record.id==RecordNamedAreaMap.record_id, RecordNamedAreaMap.named_area_id.in_(ids)).exists()
        )
        stmt = stmt.where(exists_stmt)
    if value := filtr.get('named_area_id'):
        if isinstance(value, list):
            or_list = []
            for x in value:
                or_list.append(Record.named_area_maps.any(named_area_id=x))
            stmt = stmt.where(or_(*or_list))
        else:
            stmt = stmt.where(Record.named_area_maps.any(named_area_id=value))
    if value := filtr.get('country'):
        if filtr.get('named_area_id'):
            # if has named_area_id, country filter cause 0 results
            pass
        else:
            stmt = stmt.where(Record.named_area_maps.any(named_area_id=value))
    if value := filtr.get('locality_text'):
        stmt = stmt.where(Record.locality_text.ilike(f'%{value}%'))

    if value := filtr.get('altitude'):
        if '--' in value:
            vs = value.split('--')
            value1 = vs[0]
            value2 = vs[1]

            if value1 and value2:
                stmt = stmt.where(Record.altitude>=value1, Record.altitude2<=value2)
            elif value1 and not value2:
                stmt = stmt.where(Record.altitude>=value1)
            elif not value1 and value2:
                stmt = stmt.where(Record.altitude<=value2)
        else:
            stmt = stmt.where(Record.altitude==value)

    # specimens
    if value := filtr.get('catalog_number'):
        if value2 := filtr.get('catalog_number2'):
            stmt = stmt.where(
                cast(
                    Unit.catalog_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)>=int(value),
                cast(
                    Unit.catalog_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)<=int(value2),
                Unit.catalog_number.regexp_replace('[^0-9]+', '', flags='g') != '')
            #range_list = list(range(int(value), int(value2)+1))
            #print(range_list, flush=True)
            #many_or = or_()
            #for i in range_list:
            #    many_or = or_(many_or, Unit.catalog_number.ilike(f'{i}%'))

            #stmt = stmt.where(many_or)
        else:
            stmt = stmt.where(Unit.catalog_number == value)

        # if '--' in value:
        #     value1, value2 = value.split('--')
        #     stmt = stmt.where(cast(Unit.catalog_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)>=int(value1), cast(Unit.catalog_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)<=int(value2), Unit.catalog_number.regexp_replace('[^0-9]+', '', flags='g') != '')
        # else:
        #     stmt = stmt.where(Unit.catalog_number==value)

    if value := filtr.get('type_status'):
        stmt = stmt.where(Unit.type_status.ilike(f'%{value}%'))

    return stmt

def make_admin_record_query(payload):
    qlist = []
    if qstr := payload.get('q'):
        qlist = qstr.split(' ')

    collectors = payload.get('collectors')
    taxa = payload.get('taxa')
    collection_id = payload.get('collection_id')
    record_group_id = payload.get('record_group_id')

    stmt_select = select(
        Unit.id,
        Unit.catalog_number,
        Record.id,
        Record.collector_id,
        Record.field_number,
        # text for the same reason as in make_items_stmt(): an out-of-range year
        # would raise during fetch. The caller never reads this column.
        func.to_char(Record.collect_date, 'YYYY-MM-DD').label('collect_date'),
        Record.proxy_taxon_scientific_name,
        Record.proxy_taxon_common_name,
        Record.proxy_taxon_id,
        Unit.created,
        Unit.updated,
        Record.collection_id)

    taxon_family = aliased(Taxon)
    stmt = stmt_select\
    .join(Unit, Unit.record_id==Record.id, isouter=True) \
    .join(taxon_family, taxon_family.id==Record.proxy_taxon_id, isouter=True) \
    #print(stmt, flush=True)

    many_or = or_()
    for q in qlist:
        if q:
            if q.isdigit():
                #stmt = stmt.filter(
                #    or_(Unit.catalog_number==q,
                #        Record.field_number==q,
                #        ))
                many_or = or_(many_or, or_(
                    Unit.catalog_number==q,
                    Record.field_number==q,
                ))
            elif '--' in q:
                value1, value2 = q.split('--')
                #stmt = stmt.where(cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)>=int(value1), cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)<=int(value2), Record.field_number.regexp_replace('[^0-9]+', '', flags='g') != '')
                many_or = or_(many_or, or_(cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)>=int(value1), cast(Record.field_number.regexp_replace('[^0-9]+', '', flags='g'), BigInteger)<=int(value2), Record.field_number.regexp_replace('[^0-9]+', '', flags='g') != ''))
            else:
                # stmt = stmt.filter(
                #     or_(Unit.catalog_number.ilike(f'{q}'),
                #         Record.field_number.ilike(f'{q}'),
                #         Person.full_name.ilike(f'{q}%'),
                #         Person.full_name_en.ilike(f'{q}%'),
                #         Record.proxy_taxon_scientific_name.ilike(f'{q}%'),
                #         Record.proxy_taxon_common_name.ilike(f'{q}%'),
                #         ))
                many_or = or_(many_or, or_(
                    Unit.catalog_number.ilike(f'{q}'),
                    Record.field_number.ilike(f'{q}'),
                    Person.full_name.ilike(f'{q}%'),
                    Person.full_name_en.ilike(f'{q}%'),
                    Record.proxy_taxon_scientific_name.ilike(f'{q}%'),
                    Record.proxy_taxon_common_name.ilike(f'{q}%'),
                ))

    stmt = stmt.filter(many_or)
    if collectors:
        collector_list = collectors.split(',')
        stmt = stmt.filter(Record.collector_id.in_(collector_list))

    if taxa:
        taxon_list = taxa.split(',')
        taxa_ids = []
        for tid in taxon_list:
            if t := session.get(Taxon, tid):
                taxa_ids += [x.id for x in t.get_children()]

        stmt = stmt.filter(Record.proxy_taxon_id.in_(taxa_ids))

    if collection_id:
        stmt = stmt.filter(Record.collection_id==collection_id)
    if record_group_id:
        stmt = stmt.filter(RecordGroup.id==record_group_id)
    #print(stmt)
    return stmt

def make_items_stmt(payload, auth={}, mode=''):
    stmt_select = select(
        Record.id,                          # 0
        Unit.id,                            # 1
        Record.proxy_taxon_scientific_name, # 2
        Record.proxy_taxon_common_name,     # 3
        Record.proxy_taxon_id,              # 4
        Record.collection_id,              # 5
        Record.collector_id,               # 6
        Record.field_number,               # 7
        # rendered in SQL: Postgres accepts years past datetime.MAXYEAR (9999),
        # and psycopg raises ValueError while fetching such a row. get_items()
        # only ever formats this as %Y-%m-%d, so keep it text end to end.
        func.to_char(Record.collect_date, 'YYYY-MM-DD').label('collect_date'), # 8
        Record.locality_text,              # 9
        Record.verbatim_locality,          # 10
        Record.verbatim_collector,         # 11
        Record.companion_text,             # 12
        Record.verbatim_collect_date,      # 13
        Record.source_data,                # 14
        Record.altitude,                   # 15
        Record.altitude2,                  # 16
        Record.verbatim_longitude,         # 17
        Record.verbatim_latitude,          # 18
        Record.created,                    # 19
        Record.updated,                    # 20
        Person.full_name,                  # 21
        Person.full_name_en,               # 22
        Unit.catalog_number,             # 23
        Unit.cover_image_id,               # 24
        Unit.collection_id.label('unit_collection_id'), # 25
        Record.collect_date_year,          # 26
        Record.collect_date_month,         # 27
        Record.collect_date_day,           # 28
        Record.longitude_decimal,          # 29
        Record.latitude_decimal,           # 30
    )

    taxon_family = aliased(Taxon)
    stmt = stmt_select\
        .join(Unit, Unit.record_id==Record.id, isouter=True) \
        .join(taxon_family, taxon_family.id==Record.proxy_taxon_id, isouter=True) \
        .join(Person, Record.collector_id==Person.id, isouter=True)
    #print(stmt, flush=True)

    if len(auth):
        if ids := auth.get('collection_id'):
            stmt = stmt.where(Record.collection_id.in_(ids))
        if role := auth.get('role'):
            if role != 'admin':
                stmt = stmt.where(Unit.pub_status=='P')
                stmt = stmt.where(Unit.catalog_number!='') # 有 unit, 但沒有館號

    filtr = payload['filter']
    if collection_id := filtr.get('collection_id'):
        stmt = stmt.where(Record.collection_id==collection_id)
    if record_group_id := filtr.get('record_group_id'):
        if record_group_id == 'my_tasks':
            user_id = auth.get('user_id')
            stmt = stmt.join(VolunteerTask, VolunteerTask.unit_id==Unit.id).where(
                VolunteerTask.volunteer_id==user_id
            )
        else:
            stmt = stmt.join(RecordGroupMap).where(RecordGroupMap.group_id==record_group_id)
    if annotation_type_id := filtr.get('annotation_type_id'):
        stmt = stmt.join(RecordAnnotation, RecordAnnotation.record_id==Record.id).where(
            RecordAnnotation.annotation_type_id==annotation_type_id
        )

    if q := filtr.get('q'):
        # 整理, 集合
        q_group = {}
        for val in q:
            if ':' in val:
                k, v = val.split(':')
                if k not in q_group:
                    q_group[k] = []
                q_group[k].append(v)
            elif '--' in val:
                if len(val.split('--')) == 2:
                    q_group['cont_field_number'] = val.split('--') # 只有一組AND
            else:
                if 'fts' not in q_group:
                    q_group['fts'] = []
                val = val.replace('%20', ' ')
                q_group['fts'].append(val)

        #print(q, q_group, '----', flush=True)

        # 同term用OR, 不同用AND
        for k, vlist in q_group.items():
            if k == 'collector_id':
                stmt = stmt.where(Record.collector_id.in_(vlist))
            elif k == 'taxon_id':
                taxon_ids = []
                many_or = or_()
                for v in vlist:
                    if t := session.get(Taxon, v):
                        taxon_ids += [x.id for x in t.get_children()]
                        many_or = or_(many_or, Record.proxy_taxon_id.in_(taxon_ids))
                stmt = stmt.where(many_or)
            elif k == 'record_id':
                record_ids = [v for v in vlist]
                stmt = stmt.where(Record.id.in_(record_ids))
            elif k == 'cont_field_number':
                stmt = stmt.where(field_number_condition(vlist[0], vlist[1]))
            elif k == 'fts':
                many_or = or_()
                if mode == 'raw':
                    fields = [
                        'phylum_name',
                        'phylum_name_zh',
                        'class_name',
                        'class_name_zh',
                        'order_name',
                        'order_name_zh',
                        'family_name',
                        'family_name_zh',
                        'genus_name',
                        'genus_name_zh',
                        'species_name',
                        'species_name_zh',
                        'voucher_id',
                        'unit_id',
                        'note',
                        'document_id',
                        'collector',
                        'collector_zh',
                    ] # TODO: TAIBOL0211
                    for field in fields:
                        many_or = or_(many_or, Record.source_data[field].astext.ilike(f'%{val}%'))
                else:
                    for v in vlist:
                        hybrid_name_or = try_hybrid_name_stmt(v, Record.proxy_taxon_scientific_name)
                        if str(hybrid_name_or): # if not str, will casu Boolean value clause error
                            many_or = or_(many_or, hybrid_name_or)

                        many_or = or_(
                            many_or,
                            Unit.catalog_number.ilike(f'{v}'),
                            Record.field_number.ilike(f'{v}'),
                            Person.full_name.ilike(f'%{v}%'),
                            Person.full_name_en.ilike(f'%{v}%'),
                            Record.proxy_taxon_scientific_name.ilike(f'%{v}%'),
                            Record.proxy_taxon_common_name.ilike(f'%{v}%')
                        )

                # both custom fields and normal filter many_or
                stmt = stmt.where(many_or)

    # find total
    base_stmt = stmt
    subquery = base_stmt.subquery()
    count_stmt = select(func.count()).select_from(subquery)
    total = session.execute(count_stmt).scalar()

    # order & limit
    if sort_list := payload.get('sort'):
        for sort in sort_list:
            if sort == '-id':
                stmt = stmt.order_by(desc(Record.id))
            if sort == 'field_number':
                stmt = stmt.order_by(Record.field_number_int)
            if sort == 'catalog_number':
                stmt = stmt.order_by(Unit.catalog_number)
    else:
        stmt = stmt.order_by(desc(Record.id))

    stmt = stmt.limit(payload['range'][1] - payload['range'][0])
    if payload['range'][0] > 0:
        stmt = stmt.offset(payload['range'][0])

    return stmt, total

def try_hybrid_name_stmt(q, field):

    def possible_x_multiplication(term: str) -> str:
        return [
            re.sub(r'(?<=\w)\s*x\s*(?=\w)', '×', term, flags=re.IGNORECASE),
            re.sub(r'(?<=\w)\s*x\s*(?=\w)', ' ×', term, flags=re.IGNORECASE),
            re.sub(r'(?<=\w)\s*x\s*(?=\w)', ' × ', term, flags=re.IGNORECASE),
            re.sub(r'(?<=\w)\s*x\s*(?=\w)', ' ×', term, flags=re.IGNORECASE)
        ]
    extra_try = []
    many_or = or_()
    # try taxon hybrid name
    if m := re.search(r'(?<=\w)\s*[xX]\s*(?=\w)', q):
        extra_try = possible_x_multiplication(q)
        print(extra_try, flush=True)
        for x in extra_try:
            many_or = or_(many_or, field.ilike(f'{x}%'))
        return many_or

    return None
