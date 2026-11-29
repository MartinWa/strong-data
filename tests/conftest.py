import pytest
from django.test import override_settings

from tools.compile_translations import compile_catalogs


@pytest.fixture(scope="session", autouse=True)
def compiled_catalogue(tmp_path_factory):
    """Compile the maintained catalogue so a clean checkout can render Swedish."""
    directory = tmp_path_factory.mktemp("locale")
    if not compile_catalogs(output=directory):
        yield
        return
    with override_settings(LOCALE_PATHS=[directory]):
        yield
