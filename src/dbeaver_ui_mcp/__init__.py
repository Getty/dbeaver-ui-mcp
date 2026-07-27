"""dbeaver-ui-mcp — MCP-Server für eine laufende DBeaver-Installation.

Verbindet einen KI-Assistenten mit DBeaver auf zwei Wegen: Metadaten und
Abfrageergebnisse kommen über die dbvr-CLI zurück ans Modell, und fertige
Abfragen landen über die DBeaver-Kommandozeile im Editor des Nutzers.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
