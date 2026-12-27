"""PyPI shows the README too, and there a link such as docs/gate.md leads nowhere. Every link must be a full address."""

import re

from tests.conftest import ROOT

REPO = "https://github.com/certivyn/certivyn/blob/main/"


def test_every_readme_link_works_on_pypi_and_its_file_exists():
    links = re.findall(r"\]\(([^)\s]+)\)", (ROOT / "README.md").read_text(encoding="utf-8"))
    assert [link for link in links if not link.startswith("https://")] == []
    files = [link.removeprefix(REPO).split("#")[0] for link in links if link.startswith(REPO)]
    assert len(files) >= 13 and [f for f in files if not (ROOT / f).is_file()] == []
