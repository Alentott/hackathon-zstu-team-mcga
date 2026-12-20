from io import BytesIO
from zipfile import ZipFile

import pytest

from app.services import office
from test_ingest import course, pdf


def document(kind="docx", macro=False):
    if kind in office._LEGACY:
        return office._OLE + office._LEGACY[kind].encode('utf-16le')
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(office._MODERN["." + kind], "<document/>")
        if macro:
            archive.writestr("word/vbaProject.bin", b"invalid")
    return data.getvalue()


@pytest.mark.parametrize("ext,role", [("docx","textbook"), ("pptx","slides"),
                                      ("doc","exercise"), ("ppt","slides")])
def test_preview_dedupe_and_replacement(client, course, monkeypatch, ext, role):
    calls = []
    expected = pdf("intro", "queue example")["file"][1]

    def convert(exe, root, source):
        calls.append(source)
        assert source.name == "course." + ext
        (root / "course.pdf").write_bytes(expected)
        return 0

    monkeypatch.setattr(office, "_converter", lambda: "fake")
    monkeypatch.setattr(office, "_run", convert)
    url = course + "/sources"
    content = document("." + ext if ext in ("doc", "ppt") else ext)
    upload = {"file": ("../example." + ext.upper(), content)}
    reply = client.post(url, data={"role": role}, files=upload)
    assert reply.status_code == 201, reply.text
    item = reply.json()["source"]
    assert item["name"] == "example." + ext.upper() and item["page_count"] == 2
    assert client.post(url, data={"role": role}, files=upload).json()["deduplicated"]
    assert len(calls) == 1 and not calls[0].exists()
    sid = item["id"]
    assert client.get(f"{url}/{sid}/file").content == expected
    ev = client.get(course + "/search", params={"q": "queue"}).json()["items"][0]
    assert ev["pdf_page"] == 2 and "queue" in ev["quote"]
    fail = client.post(url, data={"role": role, "replace_id": sid},
                       files={"file": ("broken.docx", b"not zip")})
    assert fail.status_code == 415
    assert client.get(f"{url}/{sid}/file").content == expected


@pytest.mark.parametrize("filename,data", [
    ("test.docx", b"PK\x03\x04corrupt"),
    ("test.pptx", document()),
    ("test.docx", document(macro=True)),
    ("test.docm", document()),
    ("test.ppt", document(".doc")),
    ("test.xls", b"test"),
])
def test_invalid_format_not_converted(client, course, monkeypatch, filename, data):
    monkeypatch.setattr(office, "_converter", lambda: pytest.fail("unexpected conversion"))
    url = course + "/sources"
    res = client.post(url, data={"role": "slides"}, files={"file": (filename, data)})
    assert res.status_code == 415 and not client.get(url).json()["items"]


def test_missing_converter(client, course, monkeypatch):
    monkeypatch.setattr(office, "_converter", lambda: None)
    res = client.post(course + "/sources", data={"role": "textbook"},
                      files={"file": ("lecture.docx", document())})
    assert res.status_code == 422 and res.json()["error"]["code"] == "OFFICE_UNAVAILABLE"
