"""PZT: ramka, tabelka, legenda i rzutnie arkuszy na własnej warstwie, nie na „0” (bywa wyłączona)."""
from pathlib import Path

import ezdxf

from generator import pzt

PRZYKLAD = Path(__file__).resolve().parents[1] / "przyklady" / "pw_final2 - ponumerowane - PZT.dxf"


def _pzt(wejscie, wynik):
    pzt.przetworz(str(wejscie), str(wynik), None, None, adresy="brak", log=lambda *a: None)
    return ezdxf.readfile(wynik)


def _sprawdz(doc):
    arkusze = [u for u in doc.layouts if pzt.RE_NAZWA_PZT.match(u.name)]
    assert arkusze
    for uk in arkusze:
        assert "0" not in {e.dxf.layer for e in uk}
        assert {e.dxf.layer for e in uk.query("INSERT")} == {"PZT_arkusz"}
    ark, obr = doc.layers.get("PZT_arkusz"), doc.layers.get("PZT_obrysy")
    assert ark.is_on() and not ark.is_frozen() and ark.dxf.get("plot", 1) == 1
    assert obr.dxf.plot == 0
    nazwy = [w.dxf.name for w in doc.layers]
    assert len(nazwy) == len(set(nazwy))
    assert doc.modelspace().query('LWPOLYLINE[layer=="PZT_obrysy"]')
    assert not doc.audit().has_errors


def test_arkusze_na_wlasnej_warstwie(tmp_path):
    doc = _pzt(PRZYKLAD, tmp_path / "1.dxf")
    _sprawdz(doc)
    # ponowne uruchomienie na pliku, w którym warstwa arkuszy jest wyłączona i zamrożona
    doc.layers.get("PZT_arkusz").off()
    doc.layers.get("PZT_arkusz").freeze()
    doc.saveas(tmp_path / "2.dxf")
    _sprawdz(_pzt(tmp_path / "2.dxf", tmp_path / "3.dxf"))
