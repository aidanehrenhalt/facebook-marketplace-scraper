from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from marketplace_scraper.__main__ import dependency_error_message


class MainEntrypointTests(unittest.TestCase):
    def test_dependency_error_points_to_project_virtual_environment(self) -> None:
        error = ModuleNotFoundError("No module named 'bs4'", name="bs4")
        with (
            patch("marketplace_scraper.__main__.Path.cwd", return_value=Path("/project")),
            patch("marketplace_scraper.__main__.Path.exists", return_value=True),
            patch("marketplace_scraper.__main__.sys.executable", "/usr/bin/python3"),
            patch(
                "marketplace_scraper.__main__.sys.argv",
                ["marketplace_scraper", "agent", "browse", "plan.json"],
            ),
        ):
            message = dependency_error_message(error)
        self.assertIn("'bs4'", message)
        self.assertIn("/usr/bin/python3", message)
        self.assertIn("/project/.venv/bin/python -m marketplace_scraper agent browse plan.json", message)
