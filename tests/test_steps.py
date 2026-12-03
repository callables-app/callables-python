import pytest

from callables import Group, deploy, registry


@pytest.fixture(autouse=True)
def clean():
    registry.clear()
    yield
    registry.clear()


def test_declared_steps_go_into_the_manifest():
    @deploy(steps=["Download data", "Render  PDF"])
    def report() -> str:
        return ""

    assert registry["report"].manifest_entry()["steps"] == ["Download data", "Render PDF"]


def test_no_steps_leaves_the_manifest_as_it_was():
    @deploy
    def plain() -> None: ...

    assert "steps" not in registry["plain"].manifest_entry()


def test_groups_pass_steps_through():
    jobs = Group("jobs")

    @jobs.deploy(steps=["One", "Two"])
    def nightly() -> None: ...

    assert registry["jobs.nightly"].steps == ["One", "Two"]


@pytest.mark.parametrize("steps, error", [
    ("Download", TypeError),
    (["Download", ""], TypeError),
    (["Download", 3], TypeError),
    (["Download", "Download"], ValueError),
    (["x" * 201], ValueError),
])
def test_bad_steps_are_caught_at_import(steps, error):
    with pytest.raises(error):
        @deploy(steps=steps)
        def f() -> None: ...
