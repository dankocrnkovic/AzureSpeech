"""Load the HA-independent modules of the component without Home Assistant.

The package __init__.py imports Home Assistant, so a stub package named
``azure_stt`` pointing at the component folder is registered instead.
"""

from pathlib import Path
import sys
import types

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "azure_stt"

if "azure_stt" not in sys.modules:
    package = types.ModuleType("azure_stt")
    package.__path__ = [str(COMPONENT)]
    sys.modules["azure_stt"] = package
sys.path.insert(0, str(Path(__file__).resolve().parent))
