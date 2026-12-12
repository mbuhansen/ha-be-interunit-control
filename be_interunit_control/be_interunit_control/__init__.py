"""BE Interunit Control: watches several packs run by Battery-Emulator (made for BMW i3), works out what they really
hold and when one of them should be balanced, and helps a pack back in."""

import os

VERSION = os.environ.get("BUILD_VERSION", "dev")
