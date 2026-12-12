"""The ESPHome platforms repeat a few values of the Python side, as codegen cannot read C++: they
must agree."""

import ast
from pathlib import Path

from thermorossi_rs485.discovery import DAY_MAX_LENGTH, DAY_PATTERN
from thermorossi_rs485.module import Setting
from thermorossi_rs485.stove import DAYS

COMPONENT = Path(__file__).parent.parent / "esphome" / "components" / "thermorossi_rs485"


def constants(name: str) -> dict[str, object]:
    """The module-level constants of a platform, evaluated."""
    tree = ast.parse((COMPONENT / name).read_text())
    values: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                values[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                try:
                    values[node.targets[0].id] = eval(  # noqa: S307 — our own file, len() of a literal
                        compile(ast.Expression(node.value), name, "eval"), {"len": len}
                    )
                except NameError:
                    continue
    return values


def test_the_numbers_have_the_ranges_of_the_settings() -> None:
    numbers = constants("number.py")["NUMBERS"]
    assert isinstance(numbers, dict)
    for setting in Setting:
        name, lowest, highest, _ = numbers[setting.key]
        assert (name, lowest, highest) == (setting.name, setting.lowest, setting.highest)


def test_the_days_are_checked_as_the_bridge_checks_them() -> None:
    texts = constants("text.py")
    assert texts["DAYS"] == DAYS
    assert texts["PATTERN"] == DAY_PATTERN
    assert texts["MAX_LENGTH"] == DAY_MAX_LENGTH
