from core.config import Settings, get_settings


def test_defaults_are_current_model_ids() -> None:
    s = Settings()
    assert s.gemini_model == "gemini-3.8-flash"
    assert s.gemini_model_lite == "gemini-3.5-flash-lite"


def test_no_key_means_replay_only(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()
    assert get_settings().replay_only
    get_settings.cache_clear()


def test_api_key_is_not_in_repr() -> None:
    assert "secret-value" not in repr(Settings(gemini_api_key="secret-value"))
