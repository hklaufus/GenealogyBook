import logging
import sys
import xml.dom.minidom as mdm

from pathlib import Path


class ChartConfig:
    """
    Reads the chart settings from config/config.xml.

    The tags the book already uses are read as-is; the chart-specific tags are all
    optional and fall back to the defaults below, so an existing config.xml keeps
    working unchanged.
    """

    __title__: str = ''
    __start_person_id__: str = None
    __language__: str = 'nl'
    __database_path__: str = '../db/sqlite.db'
    __chart_path__: str = '../out/'
    __geocache_path__: str = '../config/geocache.csv'
    __basemap_path__: str = '../cache/basemaps/'
    __scope__: str = 'ancestors+siblings'
    __max_generations__: int = 0  # 0 = unlimited

    c_valid_scopes: set[str] = {'ancestors', 'ancestors+siblings', 'all'}

    def __init__(self, p_config_file: str = '../config/config.xml'):
        v_file = Path(p_config_file)
        if not v_file.exists():
            logging.warning(f'Configuration file "{v_file}" does not exist. Current working directory: {Path.cwd()}')
            sys.exit('Aborting programme')

        self.read_config_xml(p_config_file)

        v_path = Path.cwd().joinpath(Path(self.__chart_path__)).resolve()
        if not v_path.exists():
            v_path.mkdir(parents=True)

    @staticmethod
    def __get_config_value(p_dom, p_tag_name: str, p_default: str = '') -> str:
        """
        Returns the text of the first element with the given tag name, or the default
        when the element is missing or empty.

        :param p_dom:
        :param p_tag_name:
        :param p_default:
        :return: str
        """

        v_elements = p_dom.getElementsByTagName(p_tag_name)
        if (len(v_elements) == 0) or (len(v_elements[0].childNodes) == 0):
            return p_default

        return v_elements[0].childNodes[0].nodeValue.strip()

    def read_config_xml(self, p_file_name: str) -> None:
        """
        Reads the configuration file.

        :param p_file_name:
        :return: None
        """

        v_dom = mdm.parse(p_file_name)

        # Shared with the book
        self.__title__ = self.__get_config_value(v_dom, 'Title', self.__title__)
        self.__start_person_id__ = self.__get_config_value(v_dom, 'StartPersonId', self.__start_person_id__)
        self.__language__ = self.__get_config_value(v_dom, 'Language', self.__language__)

        # Chart specific, all optional
        self.__database_path__ = self.__get_config_value(v_dom, 'DatabasePath', self.__database_path__)
        self.__chart_path__ = self.__get_config_value(v_dom, 'ChartPath', self.__chart_path__)
        self.__geocache_path__ = self.__get_config_value(v_dom, 'GeoCachePath', self.__geocache_path__)
        self.__basemap_path__ = self.__get_config_value(v_dom, 'BasemapPath', self.__basemap_path__)
        self.__scope__ = self.__get_config_value(v_dom, 'ChartScope', self.__scope__)

        v_max_generations = self.__get_config_value(v_dom, 'MaxGenerations', str(self.__max_generations__))
        try:
            self.__max_generations__ = int(v_max_generations)
        except ValueError:
            logging.warning(f'<MaxGenerations> is not a number: "{v_max_generations}". Using 0 (unlimited).')
            self.__max_generations__ = 0

        if self.__scope__ not in self.c_valid_scopes:
            logging.warning(f'<ChartScope> "{self.__scope__}" is not one of {sorted(self.c_valid_scopes)}. Using "ancestors+siblings".')
            self.__scope__ = 'ancestors+siblings'

        # The chart cannot be built without these
        if not self.__start_person_id__:
            logging.warning(f'Configuration file "{p_file_name}" has no value for <StartPersonId>')
            sys.exit('Aborting programme')
