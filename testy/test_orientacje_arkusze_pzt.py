"""Rysunki stałe: zakresy i numery arkuszy PZT na planie stacji (własna warstwa)."""
import ezdxf

from generator import orientacje, pzt


def test_rysuj_arkusze_pzt(tmp_path):
    zrodlo = ezdxf.new()
    zrodlo.modelspace().add_line((0, 0), (1, 1))
    zrodlo.saveas(tmp_path / "s.dxf")
    doc = orientacje.DxfDocument.load(tmp_path / "s.dxf")
    ark = [pzt.Arkusz(100, 200, 390, 280, nr_stacji="353", nazwa="353-1", nr_rys="2.1"),
           pzt.Arkusz(500, 200, 390, 280, nr_stacji="353", nazwa="353-2", nr_rys="2.2")]
    assert orientacje.rysuj_arkusze_pzt(doc, ark, 10000) == 2
    doc.save(tmp_path / "w.dxf")
    w = ezdxf.readfile(tmp_path / "w.dxf")
    lay = w.layers.get(orientacje.WARSTWA_ARKUSZY_PZT)
    assert lay.color == 5 and lay.is_on()
    q = f'*[layer=="{orientacje.WARSTWA_ARKUSZY_PZT}"]'
    teksty = w.modelspace().query("TEXT" + q[1:])
    assert sorted(t.dxf.text for t in teksty) == ["2.1", "2.2"]
    assert all(abs(t.dxf.height - 40.0) < 1e-6 for t in teksty)          # 4 mm w 1:10 000
    obrysy = list(w.modelspace().query("LWPOLYLINE" + q[1:]))
    assert len(obrysy) == 2 and obrysy[0].closed
    assert [tuple(p[:2]) for p in obrysy[0].get_points()][2] == (490, 480)
    assert not w.audit().has_errors
