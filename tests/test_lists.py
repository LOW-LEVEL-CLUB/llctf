"""Tests for the challenge lists and the settings."""

import json

import pytest
from utils.challenge_list import parse_challenge_list


class TestChallengeList:
    def test_ctfd(self):
        data = [
            {"id": 3, "name": "A", "category": "web", "value": 5, "solved_by_me": True},
            {"id": 4},
            "junk",
        ]
        [a] = parse_challenge_list(json.dumps({"success": True, "data": data}))
        assert (a.id, a.name, a.category, a.value, a.solved_by_me) == (
            "3",
            "A",
            "web",
            5,
            True,
        )

    def test_rctf(self):
        data = [
            {
                "id": "uuid",
                "name": "B",
                "category": "rev",
                "points": 100,
                "files": [{"url": "https://x.example/b.zip", "name": "b.zip"}],
            }
        ]
        [b] = parse_challenge_list(json.dumps({"kind": "goodChallenges", "data": data}))
        assert (b.id, b.value, b.files[0].name) == ("uuid", 100, "b.zip")

    def test_lines(self):
        found = parse_challenge_list("web: Cookies\n\njunk\ncrypto : RSA: again\n: x")
        assert [(c.category.strip(), c.name) for c in found] == [
            ("web", "Cookies"),
            ("crypto", "RSA: again"),
        ]

    @pytest.mark.parametrize("text", ["", "hello", "{}", '{"data": 3}', "[]"])
    def test_nothing(self, text):
        assert parse_challenge_list(text) == []


def test_settings():
    from db.settings import get_setting, save_setting

    assert get_setting("missing", 3) == 3
    save_setting("a", 1)
    save_setting("a", 2)
    assert get_setting("a") == 2
