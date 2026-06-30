from dealbot.core.config import Config
from dealbot.engines.base_engine import BaseEngine
from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.storage.database import DatabaseManager
from dealbot.utils.logging import Logger


def test_models_and_engine_contracts():
    ad = Ad(title="iPhone", url="https://example.com", price=200)
    search = Search(query="iPhone")

    assert ad.title == "iPhone"
    assert ad.price == 200
    assert search.query == "iPhone"

    class DummyEngine(BaseEngine):
        def run(self):
            return None

    assert DummyEngine.__abstractmethods__ == frozenset()


def test_singletons_are_shared_instances():
    config_a = Config()
    config_b = Config()
    logger_a = Logger()
    logger_b = Logger()

    assert config_a is config_b
    assert logger_a is logger_b


def test_database_manager_initializes_schema(tmp_path):
    manager = DatabaseManager(db_path=tmp_path / "arch.db")
    manager.initialize()

    assert manager.get_setting("app_name") is None
