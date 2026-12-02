"""The starter house.md in site-template: left as shipped, a brief carries exactly the
generic rules, so copying the folder and installing it changes nothing an agent is told."""

from pathlib import Path

import dispatch

TEMPLATE_HOUSE = Path(__file__).resolve().parents[2] / "site-template" / "house.md"


def test_the_starter_house_file_is_the_generic_rules_and_nothing_else():
    assert TEMPLATE_HOUSE.is_file()

    assert (dispatch.house_text(TEMPLATE_HOUSE, required=True)
            == dispatch.house_text(None, required=False))


def test_the_starter_house_file_places_every_generic_rule_once():
    lines = [line for line in TEMPLATE_HOUSE.read_text(encoding="utf-8").splitlines() if line]

    assert lines == list(dispatch.GENERIC_RULES)
