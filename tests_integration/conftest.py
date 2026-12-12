"""Run the companion integration inside a real (test) Home Assistant: it is copied into a temporary custom_components."""

import shutil
import sys

import pytest_socket
import tempfile
from pathlib import Path

SOURCE = Path(__file__).parent.parent / "be_interunit_control" / "integration" / "be_interunit_control"
_root = Path(tempfile.mkdtemp(prefix="be_ic_ha_"))
(_root / "custom_components").mkdir()
(_root / "custom_components" / "__init__.py").write_text("")
shutil.copytree(SOURCE, _root / "custom_components" / "be_interunit_control")
sys.path.insert(0, str(_root))

if sys.platform == "win32":
    # Windows' event loop makes an internal TCP socket pair, which pytest_socket blocks; no test here uses the network
    pytest_socket.disable_socket = lambda *args, **kwargs: None
    # and aiodns (Home Assistant's resolver) refuses Windows' default loop: resolve in a thread instead
    import aiohttp.connector
    import aiohttp.resolver

    aiohttp.connector.DefaultResolver = aiohttp.resolver.ThreadedResolver

import custom_components.be_interunit_control  # noqa: E402,F401 - so the loader finds this custom_components
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield

