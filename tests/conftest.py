import pytest
import respx


@pytest.fixture(autouse=True)
def offline_http():
    with respx.mock(assert_all_called=False, assert_all_mocked=True):
        yield
