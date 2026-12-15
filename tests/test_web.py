import hashlib
import re

from be_interunit_control.web import FRONTEND, index_html


def test_the_page_asks_for_the_current_files():
    html = index_html()
    for name in ("app.js", "style.css"):
        digest = hashlib.sha1((FRONTEND / name).read_bytes()).hexdigest()[:10]
        assert f'"static/{name}?v={digest}"' in html  # a new file is a new address: no stale copy in the browser
    assert not re.search(r'"static/(app\.js|style\.css)"', html)
