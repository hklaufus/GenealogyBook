import logging

import gramps_db

c_relation_start: str = 'start'
c_relation_ancestor: str = 'ancestor'
c_relation_sibling: str = 'sibling'
c_relation_other: str = 'other'

c_scope_ancestors: str = 'ancestors'
c_scope_ancestors_siblings: str = 'ancestors+siblings'
c_scope_all: str = 'all'


class CohortMember:
    """One person in the chart, with their position in the tree."""

    __handle__: str = None
    __gramps_id__: str = None
    __generation__: int = None   # 1 = the start person
    __path__: str = None         # 'M'/'F' steps from the start person, e.g. 'MFM'
    __branch__: str = None       # first step: 'paternal', 'maternal' or '' for the subject
    __relation__: str = None
    __private__: bool = False

    def __init__(self, p_handle: str, p_gramps_id: str, p_generation: int,
                 p_path: str, p_relation: str, p_private: bool = False):
        self.__handle__ = p_handle
        self.__gramps_id__ = p_gramps_id
        self.__generation__ = p_generation
        self.__path__ = p_path
        self.__relation__ = p_relation
        self.__private__ = p_private

        if len(p_path) == 0:
            self.__branch__ = ''
        elif p_path[0] == 'M':
            self.__branch__ = 'paternal'
        else:
            self.__branch__ = 'maternal'


class Cohort:
    """
    Decides who appears in the chart.

    Generalises ahnentafel_chapter.__create_generation_list__: the same father/mother
    walk with the same pedigree-collapse rule (a person who appears more than once is
    kept in the generation closest to the subject), but iterative rather than
    recursive, with a cycle guard, and with the Gramps private flag honoured.

    Private persons are *excluded from the output but still traversed*, so flagging a
    living parent private does not silently remove that whole branch of ancestors.
    """

    __members__: dict = None          # handle -> CohortMember, public persons only
    __suppressed__: int = 0           # persons dropped for being private
    __start_person_handle__: str = None
    __cache__ = None
    __scope__: str = None
    __max_generations__: int = 0

    def __init__(self, p_start_person_handle: str, p_cache, p_scope: str = c_scope_ancestors_siblings,
                 p_max_generations: int = 0):
        self.__start_person_handle__ = p_start_person_handle
        self.__cache__ = p_cache
        self.__scope__ = p_scope
        self.__max_generations__ = p_max_generations
        self.__members__ = {}
        self.__suppressed__ = 0

        self.__build__()

    def __build__(self) -> None:
        """
        Fills __members__ according to the configured scope.

        :return: None
        """

        v_generations, v_paths = self.__walk_ancestors__()

        if self.__scope__ == c_scope_all:
            self.__cache__.__cursor__.execute('SELECT handle FROM person')
            for (v_handle,) in self.__cache__.__cursor__.fetchall():
                if v_handle not in v_generations:
                    v_generations[v_handle] = 0
                    v_paths[v_handle] = ''

        v_siblings = {}
        if self.__scope__ == c_scope_ancestors_siblings:
            v_siblings = self.__collect_siblings__(v_generations, v_paths)

        for v_handle, v_generation in sorted(v_generations.items(), key=lambda v_item: v_item[1]):
            v_relation = c_relation_ancestor
            if v_handle == self.__start_person_handle__:
                v_relation = c_relation_start
            elif v_generation == 0:
                v_relation = c_relation_other

            self.__add_member__(v_handle, v_generation, v_paths[v_handle], v_relation)

        for v_handle, (v_generation, v_path) in v_siblings.items():
            if v_handle not in v_generations:
                self.__add_member__(v_handle, v_generation, v_path, c_relation_sibling)

        logging.info(f'Cohort: {len(self.__members__)} persons, {self.__suppressed__} suppressed as private')

    def __add_member__(self, p_handle: str, p_generation: int, p_path: str, p_relation: str) -> None:
        """
        Adds one person, unless Gramps marks them private.

        :param p_handle:
        :param p_generation:
        :param p_path:
        :param p_relation:
        :return: None
        """

        v_person = self.__cache__.get_person(p_handle)
        if v_person is None:
            return

        if v_person.__private__:
            self.__suppressed__ = self.__suppressed__ + 1
            return

        self.__members__[p_handle] = CohortMember(
            p_handle=p_handle,
            p_gramps_id=v_person.__gramps_id__,
            p_generation=p_generation,
            p_path=p_path,
            p_relation=p_relation,
            p_private=False)

    def __walk_ancestors__(self) -> tuple[dict, dict]:
        """
        Walks father and mother links outwards from the start person.

        Keeps the smallest generation index per person, so a person reached twice
        through pedigree collapse lands in the generation closest to the subject. The
        visited test also terminates a cycle in the parent links, which the recursive
        version in ahnentafel_chapter would follow forever.

        :return: (generation per handle, path per handle)
        """

        v_generations: dict = {}
        v_paths: dict = {}
        v_queue: list = [(self.__start_person_handle__, 1, '')]

        while len(v_queue) > 0:
            v_handle, v_generation, v_path = v_queue.pop(0)

            if v_handle is None:
                continue

            if (self.__max_generations__ > 0) and (v_generation > self.__max_generations__):
                continue

            if (v_handle in v_generations) and (v_generations[v_handle] <= v_generation):
                continue

            v_person = self.__cache__.get_person(v_handle)
            if (v_person is None) or (v_person.__handle__ is None):
                continue

            v_generations[v_handle] = v_generation
            v_paths[v_handle] = v_path

            v_queue.append((v_person.get_father_handle(), v_generation + 1, v_path + 'M'))
            v_queue.append((v_person.get_mother_handle(), v_generation + 1, v_path + 'F'))

        return v_generations, v_paths

    def __collect_siblings__(self, p_generations: dict, p_paths: dict) -> dict:
        """
        Siblings of the ancestors, at the same generation index as the ancestor they
        belong to, matching what the book does.

        A sibling inherits the path of the ancestor they stand beside, so they are
        attributed to the same branch of the tree.

        :param p_generations:
        :param p_paths:
        :return: dict handle -> (generation, path)
        """

        v_siblings: dict = {}

        for v_handle, v_generation in p_generations.items():
            v_person = self.__cache__.get_person(v_handle)
            if v_person is None:
                continue

            for v_sibling_handle in v_person.get_sibling_handles():
                if v_sibling_handle is None:
                    continue

                if v_sibling_handle in p_generations:
                    continue

                v_existing = v_siblings.get(v_sibling_handle)
                if (v_existing is None) or (v_existing[0] > v_generation):
                    v_siblings[v_sibling_handle] = (v_generation, p_paths[v_handle])

        return v_siblings

    #
    # Access
    #

    def __len__(self) -> int:
        return len(self.__members__)

    def get_members(self) -> dict:
        """
        :return: dict handle -> CohortMember
        """

        return self.__members__

    def get_handles(self) -> list[str]:
        """
        :return: list[str]
        """

        return list(self.__members__.keys())

    def get_member(self, p_handle: str) -> CohortMember | None:
        """
        :param p_handle:
        :return: CohortMember, or None
        """

        return self.__members__.get(p_handle)

    def get_suppressed_count(self) -> int:
        """
        How many persons were left out because Gramps marks them private.

        :return: int
        """

        return self.__suppressed__

    def get_generation_counts(self) -> dict:
        """
        Number of persons per generation, for the report.

        :return: dict
        """

        v_counts: dict = {}
        for v_member in self.__members__.values():
            v_counts[v_member.__generation__] = v_counts.get(v_member.__generation__, 0) + 1

        return dict(sorted(v_counts.items()))


def get_start_person_handle(p_gramps_id: str, p_cursor) -> str | None:
    """
    Looks up the start person by their Gramps ID.

    :param p_gramps_id:
    :param p_cursor:
    :return: str, or None when the ID is not in the database
    """

    return gramps_db.get_person_handle_by_gramps_id(p_gramps_id, p_cursor)
