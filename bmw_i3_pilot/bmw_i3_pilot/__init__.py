"""BMW i3 Battery Pilot: watches BMW i3 packs run by Battery-Emulator, works out what they really hold and
when one of them should be balanced."""

import os

VERSION = os.environ.get("BUILD_VERSION", "dev")
