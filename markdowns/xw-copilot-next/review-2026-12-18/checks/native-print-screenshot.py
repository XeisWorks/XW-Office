import os
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import MagicMock

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import xw_office.print_center.window as module
from xw_office.core.config import PrintingSection
from xw_office.print_center.models import PrintArticle
from xw_office.print_center.service import PrintCenterService

output = Path(__file__).resolve().parents[4] / ".tmp" / "copilot-next"
output.mkdir(parents=True, exist_ok=True)
module.QSettings = lambda *args: QSettings(
    str(output / "synthetic-print-settings.ini"), QSettings.Format.IniFormat
)
app = QApplication([])
service = MagicMock(spec=PrintCenterService)
service.printing_settings.return_value = PrintingSection()
service.list_articles.return_value = [
    PrintArticle(
        id="office:DEMO-1:",
        name="Synthetisches Testheft für eine lange Besetzung",
        source="official",
        sku="DEMO-1",
        pdf_path="demo-one.pdf",
        profile_id="noten_simplex",
    ),
    PrintArticle(
        id="office:DEMO-2:",
        name="Synthetisches Testheft für eine lange Besetzung",
        source="official",
        sku="DEMO-2",
        pdf_path="demo-two.pdf",
        profile_id="noten_simplex",
    ),
]
service.shutdown.return_value = True
window = module.PrintCenterWindow(service)
window.resize(1000, 620)
window.show()
end = monotonic() + 6
while window._worker is not None and monotonic() < end:
    app.processEvents()
    sleep(0.03)
app.processEvents()
assert window._worker is None
assert window._preferred is not None
assert window.grab().save(
    str(output / f"print-center-{os.environ.get('QT_SCALE_FACTOR', '1')}.png")
)
print("rendered", window.size().width(), window.size().height(), "DPR", window.devicePixelRatioF())
window.close()
service.print_article.assert_not_called()
