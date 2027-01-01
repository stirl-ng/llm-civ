import pytest

from play import player


def test_every_player_file_loads():
    assert {"sonnet", "sonnet-pi", "gpt", "gpt-pi"} <= set(player.names())
    for name in player.names():
        assert player.load(name).name == name


def test_changes_go_on_top_of_the_file(tmp_path):
    file = tmp_path / "mine.yaml"
    file.write_text("harness: pi\nprovider: openrouter\nmodel: some/model\nwithout: [get_map]\ntool_set: no-map\n")
    mine = player.load(str(file), effort="high", model=None)
    assert (mine.name, mine.model, mine.effort, mine.without) == ("mine", "some/model", "high", ("get_map",))


@pytest.mark.parametrize("settings, problem", [
    ("harness: claude\nprovider: openai", "only Claude models"),
    ("harness: pi\nprovider: openai\nmodel: m\ncontext: 100", "model_window"),
    ("harness: pi\nmodel: m", "provider and a model"),
    ("harness: pi\nefort: high", "unknown settings"),
    ("harness: codex\nprovider: mine\nmodel: m", "base_url"),
    ("harness: pi\ntool_set: few", "go together"),
    ("model: m", "no harness"),
])
def test_mistakes_are_named(tmp_path, settings, problem):
    file = tmp_path / "bad.yaml"
    file.write_text(settings)
    with pytest.raises(ValueError, match=problem):
        player.load(str(file))
