"""Tests for Markdown recipe export and import."""

from lanimret.recipes import Recipe, RecipeCell, dump_recipe_markdown, load_recipe_markdown


def test_round_trip_recipe():
    original = Recipe(
        title="Log Analysis",
        cwd="/var/log",
        cells=[
            RecipeCell(command="head -n 5 access.log", title="Inspect headers"),
            RecipeCell(
                command="cat access.log \\\n  | grep 500 \\\n  | sort | uniq -c",
                title="Count 500s",
            ),
        ],
    )
    md = dump_recipe_markdown(original)
    loaded = load_recipe_markdown(md)

    assert loaded.title == "Log Analysis"
    assert loaded.cwd == "/var/log"
    assert len(loaded.cells) == 2
    assert loaded.cells[0].title == "Inspect headers"
    assert loaded.cells[0].command == "head -n 5 access.log"
    assert loaded.cells[1].title == "Count 500s"
    assert "| grep 500" in loaded.cells[1].command


def test_ignore_non_shell_fences():
    md = """# Mixed Doc

## Python snippet
```python
print("ignore me")
```

## Shell snippet
```sh
echo "keep me"
```
"""
    loaded = load_recipe_markdown(md)
    assert len(loaded.cells) == 1
    assert loaded.cells[0].command == 'echo "keep me"'
