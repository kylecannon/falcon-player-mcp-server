import pytest

from fake_fpp import FakeFpp


@pytest.fixture
def fake_fpp():
    fake = FakeFpp()
    fake.address = fake.start()
    yield fake
    fake.stop()
