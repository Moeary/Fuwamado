"""Extraction, model editing, PSD exchange and conversion, without a UI framework.

Brought along from LpkUnpackerGUI's app/core and kept close to it, so fixes can
travel both ways. What the desktop app adds on top is in app/ui.
"""
import os
import tempfile

# macOS hands out /var/…, a link to /private/var/…. The editing sessions compare
# resolved paths with their working copy's and would take every asset for a stray one.
tempfile.tempdir = os.path.realpath(tempfile.gettempdir())
