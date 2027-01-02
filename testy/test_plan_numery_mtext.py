"""Numery słupów jako MTEXT (rysunki bez stacji trafo, poprawiane ręcznie) - plan je odczytuje."""
import ezdxf

from generator.plan import Plan


def test_numery_mtext_bez_stacji(tmp_path):
    doc = ezdxf.new()
    doc.blocks.new("E").add_circle((0, 0), 0.5)
    msp = doc.modelspace()
    for i, x in enumerate((0, 40, 80), 1):
        msp.add_blockref("E", (x, 0), dxfattribs={"layer": "0" if i == 2 else "_MM slupy"})
        mt = msp.add_mtext(str(i), dxfattribs={"layer": "_numery", "char_height": 3, "rotation": 30})
        mt.set_location((x + 3.5, 2.0), attachment_point=5)
    # numer nieużywany (bez symbolu słupa) - nie może trafić do sąsiada
    msp.add_mtext("92", dxfattribs={"layer": "_numery"}).set_location((45, -6), attachment_point=5)
    # numer jako zwykły TEXT wyrównany do środka - punkt wyrównania
    msp.add_blockref("E", (120, 0))
    msp.add_text("4", dxfattribs={"layer": "_numery", "height": 3}).set_placement(
        (123.5, 2), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    msp.add_lwpolyline([(0, 0), (120, 0)], dxfattribs={"layer": "!tele"})
    doc.saveas(tmp_path / "p.dxf")
    p = Plan(str(tmp_path / "p.dxf"))
    assert sorted((s.x, s.numer) for s in p.slupy) == [(0, "1"), (40, "2"), (80, "3"), (120, "4")]
    assert not p.obszary and not p.ostrzezenia


def test_slup_blizniaczy_jeden_numer(tmp_path):
    """Dwa symbole ~1 m od siebie = słup bliźniaczy: jeden słup, jeden numer; słupy 4 m od siebie - osobne."""
    doc = ezdxf.new()
    doc.blocks.new("E").add_circle((0, 0), 0.5)
    msp = doc.modelspace()
    for x, y in ((0, 0), (0.6, -0.77), (40, 0), (44, 0)):
        msp.add_blockref("E", (x, y), dxfattribs={"layer": "_MM slupy"})
    for n, x in (("87", 0), ("88", 40), ("89", 44)):
        msp.add_mtext(n, dxfattribs={"layer": "_numery"}).set_location((x + 3.5, 3.0), attachment_point=5)
    msp.add_lwpolyline([(0.3, -0.38), (40, 0), (44, 0)], dxfattribs={"layer": "!tele"})
    doc.saveas(tmp_path / "p.dxf")
    p = Plan(str(tmp_path / "p.dxf"))
    assert sorted(s.numer for s in p.slupy) == ["87", "88", "89"]
    assert not p.ostrzezenia
    pary = {frozenset((p.slupy[z.a].numer, p.slupy[z.b].numer)) for z in p.przesla}
    assert pary == {frozenset(("87", "88")), frozenset(("88", "89"))}
