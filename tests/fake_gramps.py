"""
An in-memory Gramps database filled with an invented family.

Never copy anything from a real Gramps database into the tests; see Privacy in CLAUDE.md.
"""

import json
import sqlite3

import gramps_db


def make_date(p_day=0, p_month=0, p_year=0, p_end=None, p_modifier=0) -> dict:
    """
    A date in Gramps' JSON format. Zero means that part is unknown. p_end is a
    (day, month, year) tuple that turns the date into a range or a span.
    """

    v_dateval = [p_day, p_month, p_year, False]
    if p_end is not None:
        v_dateval = v_dateval + [*p_end, False]

    return {'calendar': 0, 'modifier': p_modifier, 'quality': 0, 'dateval': v_dateval, 'text': '',
            'sortval': p_year * 372 + p_month * 31 + p_day, 'newyear': 0}


class FakeGramps:
    """Builds the tables that the data model classes read. Handles double as Gramps IDs."""

    def __init__(self):
        self.connection = sqlite3.connect(':memory:')
        self.cursor = self.connection.cursor()

        self.cursor.execute('CREATE TABLE person (handle TEXT, gramps_id TEXT, json_data TEXT)')
        self.cursor.execute('CREATE TABLE place (handle TEXT, enclosed_by TEXT, json_data TEXT)')
        for v_table in ('family', 'event', 'note', 'media'):
            self.cursor.execute(f'CREATE TABLE {v_table} (handle TEXT, json_data TEXT)')
        self.cursor.execute('CREATE TABLE tag (handle TEXT, name TEXT, json_data TEXT)')

    def close(self) -> None:
        self.connection.close()

    def add_person(self, p_handle, p_given='Jan', p_surname='Voorbeeld', p_gender=gramps_db.c_gender_male, p_call='',
                   p_events=(), p_families=(), p_parents=(), p_private=False) -> None:
        """p_events holds event handles. Birth and death are recognised by their event type."""

        v_types = [self.__get_event_type(v_event) for v_event in p_events]
        v_data = {
            'handle': p_handle, 'gramps_id': p_handle, 'gender': p_gender,
            'primary_name': {'call': p_call, 'first_name': p_given, 'surname_list': [{'surname': p_surname}]},
            'alternate_names': [],
            'birth_ref_index': v_types.index(gramps_db.c_event_birth) if gramps_db.c_event_birth in v_types else -1,
            'death_ref_index': v_types.index(gramps_db.c_event_death) if gramps_db.c_event_death in v_types else -1,
            'event_ref_list': [self.__make_event_ref(v_event, gramps_db.c_role_primary) for v_event in p_events],
            'family_list': list(p_families), 'parent_family_list': list(p_parents),
            'media_list': [], 'address_list': [], 'attribute_list': [], 'urls': [], 'citation_list': [],
            'note_list': [], 'change': 0, 'tag_list': [], 'private': p_private, 'person_ref_list': []}
        self.cursor.execute('INSERT INTO person VALUES (?, ?, ?)', [p_handle, p_handle, json.dumps(v_data)])

    def add_family(self, p_handle, p_father=None, p_mother=None, p_children=(), p_events=()) -> None:
        v_type = {'string': '', 'value': 1}
        v_data = {
            'handle': p_handle, 'gramps_id': p_handle, 'father_handle': p_father, 'mother_handle': p_mother,
            'child_ref_list': [{'ref': v_child, 'private': False, 'citation_list': [], 'note_list': [],
                                'frel': v_type, 'mrel': v_type} for v_child in p_children],
            'type': v_type,
            'event_ref_list': [self.__make_event_ref(v_event, gramps_db.c_role_family) for v_event in p_events],
            'media_list': [], 'attribute_list': [], 'citation_list': [], 'note_list': [], 'change': 0,
            'tag_list': [], 'private': False}
        self.cursor.execute('INSERT INTO family VALUES (?, ?)', [p_handle, json.dumps(v_data)])

    def add_event(self, p_handle, p_type, p_date=None, p_place='', p_description='', p_scanned=False,
                  p_private=False) -> None:
        v_media = [{'ref': 'O9999', 'private': False, 'citation_list': [], 'note_list': [], 'attribute_list': [],
                    'rect': None}] if p_scanned else []
        v_data = {
            'handle': p_handle, 'gramps_id': p_handle, 'type': {'string': '', 'value': p_type}, 'date': p_date,
            'description': p_description, 'place': p_place, 'citation_list': [], 'note_list': [],
            'media_list': v_media, 'attribute_list': [], 'change': 0, 'tag_list': [], 'private': p_private}
        self.cursor.execute('INSERT INTO event VALUES (?, ?)', [p_handle, json.dumps(v_data)])

    def add_place(self, p_handle, p_name, p_type, p_enclosed_by='', p_latitude='', p_longitude='', p_type_name='',
                  p_private=False) -> None:
        """Like Gramps, an outermost place has an empty string for the place enclosing it."""

        v_data = {
            'handle': p_handle, 'gramps_id': p_handle, 'title': '', 'lat': p_latitude, 'long': p_longitude,
            'placeref_list': [], 'name': {'date': None, 'lang': '', 'value': p_name}, 'alt_names': [],
            'place_type': {'string': p_type_name, 'value': p_type}, 'code': '', 'alt_loc': [], 'urls': [],
            'media_list': [], 'citation_list': [], 'note_list': [], 'change': 0, 'tag_list': [],
            'private': p_private}
        self.cursor.execute('INSERT INTO place VALUES (?, ?, ?)', [p_handle, p_enclosed_by, json.dumps(v_data)])

    def __get_event_type(self, p_handle) -> int:
        self.cursor.execute('SELECT json_data FROM event WHERE handle=?', [p_handle])
        return json.loads(self.cursor.fetchone()[0])['type']['value']

    @staticmethod
    def __make_event_ref(p_handle, p_role) -> dict:
        return {'private': False, 'note_list': [], 'attribute_list': [], 'ref': p_handle,
                'role': {'string': '', 'value': p_role}}


def add_places(p_gramps: FakeGramps) -> None:
    """Street in village in province in country. Only the village and the country have coordinates."""

    p_gramps.add_place('P9001', 'Nederland', gramps_db.c_place_type_country, p_latitude='52.0', p_longitude='5.5')
    p_gramps.add_place('P9002', 'Voorbeeldprovincie', gramps_db.c_place_type_province, 'P9001')
    p_gramps.add_place('P9003', 'Voorbeelddorp', gramps_db.c_place_type_village, 'P9002', '51.5', '5.0')
    p_gramps.add_place('P9004', 'Voorbeeldstraat', gramps_db.c_place_type_street, 'P9003')
    p_gramps.add_place('P9005', 'Testdorp', gramps_db.c_place_type_village, 'P9002')


def make_family() -> FakeGramps:
    """
    Three generations: Jan (I9001) and his sister Anna (I9002), their parents Piet
    (I9003) and Maria (I9004), Piet's brother Kees (I9007), and Piet's parents Willem
    (I9005) and Truus (I9006). Truus is marked private.
    """

    v_gramps = FakeGramps()
    add_places(v_gramps)

    v_gramps.add_event('E9001', gramps_db.c_event_birth, make_date(2, 3, 1900), 'P9004', p_scanned=True)
    v_gramps.add_event('E9002', gramps_db.c_event_death, make_date(4, 5, 1970), 'P9003')
    v_gramps.add_event('E9003', gramps_db.c_event_marriage, make_date(6, 7, 1895), 'P9003', p_scanned=True)
    v_gramps.add_event('E9004', gramps_db.c_event_occupation, make_date(0, 0, 1925), 'P9003', 'Bakker')
    v_gramps.add_event('E9005', gramps_db.c_event_birth, make_date(1, 2, 1870), 'P9005')

    v_woman = gramps_db.c_gender_female
    v_gramps.add_person('I9001', 'Jan Test', p_call='Jan', p_events=['E9004', 'E9001', 'E9002'], p_parents=['F9001'])
    v_gramps.add_person('I9002', 'Anna', p_gender=v_woman, p_parents=['F9001'])
    v_gramps.add_person('I9003', 'Piet', p_events=['E9005'], p_families=['F9001'], p_parents=['F9002'])
    v_gramps.add_person('I9004', 'Maria', 'Proefman', v_woman, p_families=['F9001'])
    v_gramps.add_person('I9005', 'Willem', p_families=['F9002'])
    v_gramps.add_person('I9006', 'Truus', 'Fictief', v_woman, p_families=['F9002'], p_private=True)
    v_gramps.add_person('I9007', 'Kees', p_parents=['F9002'])

    v_gramps.add_family('F9001', 'I9003', 'I9004', ['I9001', 'I9002'], ['E9003'])
    v_gramps.add_family('F9002', 'I9005', 'I9006', ['I9003', 'I9007'])

    return v_gramps
