from pathlib import Path

import fitz
import pytest

from xw_office.core import onedrive_paths
from xw_office.services.layout import service as layout_service
from xw_office.services.layout.service import LayoutToolsService, _insert_side_watermark, _watermark_output_path


def test_watermark_output_replaces_gesamt_token(tmp_path: Path) -> None:
    source = tmp_path / "Test Piece GESAMT.pdf"

    result = _watermark_output_path(source, tmp_path, "Anna Example")

    assert result == tmp_path / "Test Piece - Anna Example.pdf"


def test_watermark_output_uses_collision_suffix(tmp_path: Path) -> None:
    source = tmp_path / "Test Piece GESAMT.pdf"
    (tmp_path / "Test Piece - Anna Example.pdf").write_bytes(b"old")

    result = _watermark_output_path(source, tmp_path, "Anna Example")

    assert result == tmp_path / "Test Piece - Anna Example (2).pdf"


def test_side_watermark_default_font_size_is_eleven_points() -> None:
    calls: list[dict[str, object]] = []

    class _Page:
        rect = type("Rect", (), {"width": 595.0, "height": 842.0})()

        def insert_text(self, point: object, text: str, **kwargs: object) -> None:
            calls.append(kwargs)

    fitz = type(
        "Fitz",
        (),
        {"get_text_length": staticmethod(lambda text, fontname, fontsize: 100.0)},
    )()

    _insert_side_watermark(fitz, [_Page()], "Anna Example")

    assert [call["fontsize"] for call in calls] == [11.0, 11.0]


@pytest.mark.parametrize("name", ["Łukasz Černý & 田中 太郎", "Test Ensemble " + "A" * 120])
def test_watermark_keeps_the_complete_license_name_on_both_sides(tmp_path: Path, name: str) -> None:
    source = tmp_path / "Score.pdf"
    with fitz.open() as document:
        document.new_page()
        document.save(source)

    output = LayoutToolsService().watermark_side_a4_pdf(
        source, output_dir=tmp_path, user_name=name, license_id="XW-12345-AB0123456789"
    )

    with fitz.open(output) as document:
        assert document[0].get_text().count(name) == 2
        assert document[0].get_text().count("XW-12345-AB0123456789") == 2
    with fitz.open(source) as document:
        assert document[0].get_text() == ""


def test_watermark_retries_a_filename_reserved_by_another_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "Score.pdf"
    with fitz.open() as document:
        document.new_page()
        document.save(source)
    first_choice = tmp_path / "Score - Anna Example.pdf"

    def choose_path(source_pdf: Path, target_dir: Path, user_name: str) -> Path:
        selected = _watermark_output_path(source_pdf, target_dir, user_name)
        if selected == first_choice:
            first_choice.write_bytes(b"another order reserved this output")
        return selected

    monkeypatch.setattr(layout_service, "_watermark_output_path", choose_path)
    output = LayoutToolsService().watermark_side_a4_pdf(source, output_dir=tmp_path, user_name="Anna Example")

    assert first_choice.read_bytes() == b"another order reserved this output"
    assert output.name == "Score - Anna Example (2).pdf"
    with fitz.open(output) as document:
        assert "Anna Example" in document[0].get_text()
        assert "License ID" not in document[0].get_text()


def test_watermark_resolves_account_relative_output_on_this_pc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "custom sync root"
    root.mkdir()
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive - XeisWorks", root)])
    source = tmp_path / "Piece GESAMT.pdf"
    with fitz.open() as document:
        document.new_page()
        document.save(source)

    output = LayoutToolsService().watermark_side_a4_pdf(
        source, output_dir=r"OneDrive - XeisWorks\02 XeisWorks\24 Digitale Lizensierung", user_name="Anna Example"
    )

    assert output == root / "02 XeisWorks" / "24 Digitale Lizensierung" / "Piece - Anna Example.pdf"
    with fitz.open(output) as document:
        assert "Anna Example" in document[0].get_text()


def test_watermark_missing_account_does_not_create_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [])
    source = tmp_path / "piece.pdf"
    source.write_bytes(b"%PDF-1.4")
    with pytest.raises(ValueError, match="nicht verfügbar"):
        LayoutToolsService().watermark_side_a4_pdf(
            source, output_dir=r"OneDrive - XeisWorks\licenses", user_name="Anna Example"
        )
    assert not (tmp_path / "OneDrive - XeisWorks").exists()
