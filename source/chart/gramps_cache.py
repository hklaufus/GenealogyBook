import family
import person


class GrampsCache:
    """
    Handle-keyed cache in front of the Gramps data model classes.

    person.Person and family.Family re-query the database on every construction, and
    each one also builds Note, Tag and MediaRef objects that query again. The book
    can absorb that; the chart cannot, because it touches every person and every
    family several times. Nothing here changes the data classes themselves.
    """

    __cursor__ = None
    __persons__: dict = None
    __families__: dict = None

    def __init__(self, p_cursor):
        self.__cursor__ = p_cursor
        self.__persons__ = {}
        self.__families__ = {}

    def get_person(self, p_person_handle: str):
        """
        :param p_person_handle:
        :return: person.Person, or None when the handle is empty
        """

        if p_person_handle is None:
            return None

        if p_person_handle not in self.__persons__:
            self.__persons__[p_person_handle] = person.Person(p_person_handle, self.__cursor__)

        return self.__persons__[p_person_handle]

    def get_family(self, p_family_handle: str):
        """
        :param p_family_handle:
        :return: family.Family, or None when the handle is empty
        """

        if p_family_handle is None:
            return None

        if p_family_handle not in self.__families__:
            self.__families__[p_family_handle] = family.Family(p_family_handle, self.__cursor__)

        return self.__families__[p_family_handle]

    def get_statistics(self) -> dict:
        """
        How many distinct objects were read, for the report.

        :return: dict
        """

        return {'persons': len(self.__persons__), 'families': len(self.__families__)}
