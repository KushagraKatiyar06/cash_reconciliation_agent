import pytest

from recon.db.connection import connect, init_db


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "recon.db")
    init_db(c)
    yield c
    c.close()
