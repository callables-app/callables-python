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


def test_check_warns_about_steps_missing_from_the_declared_list():
    from callables import progress
    from callables.checks import _check_steps

    @deploy(steps=["Download", "Render PDF"])
    def report(name: str) -> str:
        with progress.step("Download"):
            pass
        with progress.step(f"Sync {name}"):  # built at run time: not checked
            pass
        with progress.step("Rendering", id="Render PDF"):
            pass
        progress.skip("Emial report")
        return ""

    issues = _check_steps(registry["report"].manifest_entry())
    assert [i["message"].split("'")[1] for i in issues] == ["Emial report"]
    assert issues[0]["level"] == "warning"


def test_check_says_nothing_without_declared_steps():
    from callables import progress
    from callables.checks import _check_steps

    @deploy
    def free() -> None:
        with progress.step("Anything"):
            pass

    assert _check_steps(registry["free"].manifest_entry()) == []
