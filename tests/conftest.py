"""Load the HA-independent modules of the component without Home Assistant.

The package __init__.py imports Home Assistant, so a stub package named
``azure_speech`` pointing at the component folder is registered instead.
"""

from pathlib import Path
import sys
import types

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "azure_speech"

if "azure_speech" not in sys.modules:
    package = types.ModuleType("azure_speech")
    package.__path__ = [str(COMPONENT)]
    sys.modules["azure_speech"] = package
sys.path.insert(0, str(Path(__file__).resolve().parent))
