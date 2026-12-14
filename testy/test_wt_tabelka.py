"""WT: teksty tabelki arkusza nie wychodzą poza ramkę na wydruku PDF."""
import ezdxf
from ezdxf.tools.text_size import mtext_size

from generator.warunki import arkusze as ark


def _tabelka():
    doc = ezdxf.new()
    psp = doc.paperspace()
    for x in (0, 12, 30, 47):                       # pionowe linie komórek
        psp.add_line((x, 0), (x, 20))
    etykieta = psp.add_mtext("{\\fArial|b1|i0|c238|p34;Nr rysunku:}",
                             dxfattribs={"char_height": 1.3, "insert": (0.5, 15), "attachment_point": 4})
    psp.add_mtext("{\\fArial|b1|i0|c238|p34;Branża:}",
                  dxfattribs={"char_height": 1.3, "insert": (30.9, 15), "attachment_point": 4})
    branza = psp.add_mtext("{\\W0.8;\\fArial|b1|i0|c238|p34;Telekomunikacja}",
                           dxfattribs={"char_height": 2.0, "insert": (38.5, 10), "attachment_point": 5})
    return doc, list(psp), etykieta, branza


def test_etykieta_w_jednej_linii():
    doc, encje, etykieta, _ = _tabelka()
    assert mtext_size(etykieta).total_height > 2 * 1.3 * 0.9          # bez poprawki: dwie linie
    ark.nie_lam_etykiet(encje)
    assert mtext_size(etykieta).total_height < 1.3 * 1.5
    assert "|b1|i0|c238|p34;Nr\\~rysunku:" in etykieta.text           # kod czcionki nietknięty


def test_branza_miesci_sie_w_komorce():
    doc, encje, _, branza = _tabelka()
    ark.ustaw_branze(encje, 1.75)
    assert "\\W" not in branza.text
    assert branza.dxf.char_height < 1.75
    assert ark._szerokosc_tekstu(branza) <= 47 - 30 - 2 * ark.MARGINES_KOMORKI + 0.05
    assert abs(branza.dxf.insert.x - 38.5) < 0.01                     # środek komórki
