from pathlib import Path


def test_pdf_assets_round_trip():
    from app.services.demo import read_demo

    assets = Path(__file__).resolve().parents[1] / "fixtures" / "demo"
    pages = {key: read_demo(assets, key)[1] for key in ("T", "S", "W")}
    assert [len(v) for v in pages.values()] == [4, 4, 2]
    assert "读取栈顶只返回栈顶元素，不移除它。" in pages["T"][2]
    assert "本节不要求掌握双端队列。" in pages["S"][0]
    assert "练习二：普通空队列依次加入 2、5、8，移出一个，返回什么？" in pages["W"][0]


def test_separate_course_resources(client):
    def create():
        response = client.post("/api/v1/courses", json={"mode": "demo", "title": "样课"})
        assert response.status_code == 201 and response.json()["revision"] == 1
        return "/api/v1/courses/" + response.json()["id"]

    a, b = create(), create()
    sources = client.get(a + "/sources").json()["items"]
    assert {s["role"]: s["page_count"] for s in sources} == {"textbook": 4, "slides": 4, "exercise": 2}
    item = client.get(a + "/search?q=后进先出").json()["items"][0]
    assert client.get(b + "/evidence/" + item["id"]).status_code == 404
    assert client.get(b + "/sources/" + item["source_id"] + "/file").status_code == 404
