import json
from uuid import uuid4

import httpx
import pytest

from app.main import create_app
from test_model_settings import browser, local, MODELS, ROOT
from test_ingest import pdf


@pytest.fixture
def chat(local):
    calls = []
    def handle(req):
        data = json.loads(req.content)
        calls.append(json.loads(data["messages"][1]["content"]))
        quote = calls[-1]["sources"][0]["text"]
        if "fake" in calls[-1]["question"]:
            quote = "invented"
        response = {"answer":"解释","refs":[{"index":1,"quote":quote}]}
        if "supplement" in data["messages"][0]["content"]:
            response["supplement"]="补充例子"
        if calls[-1]["question"]=="only supplement":
            response={"answer":"","refs":[],"supplement":"速度乘以时间，得到三十米。"}
        return httpx.Response(200, json={"model": data["model"], "choices": [
            {"finish_reason": "length" if calls[-1]["question"] == "simulate length" else "stop", "message": {"content": json.dumps(response)}}]})

    app = create_app(local, credential_store=None, model_transport=httpx.MockTransport(handle))
    c = browser(app)
    c.put(MODELS, json={"enabled": True, "api_key":uuid4().hex}).raise_for_status()
    def post(url, key=None, **kwargs):
        return c.post(url, headers={"Idempotency-Key":key or str(uuid4())}, **kwargs)
    cid = post(ROOT+'/courses',json={"title":"聊天","mode":"custom"}).json()["id"]
    yield post, ROOT+'/courses/'+cid, calls
    c.close()


def test_slide_chat_and_followup(chat):
    post, path, calls = chat
    r = post(path+'/sources', data={"role":"slides"}, files=pdf("queue first in first out"))
    body = {"revision":r.json()["revision"], "question":"queue","role":"slides"}
    url = path+'/chat'
    p = post(url,json=body).json()['preview']
    assert p["snippets"] == ["queue first in first out"] and not calls
    approved = dict(body,allow_remote=True,consent_token=p["token"])
    assert post(url,json=approved).status_code == 403 and not calls
    result = post(url,p["idempotency_key"],json=approved).json()
    assert result['answer']=='解释' and result['usage']['calls']==1
    assert post(url,p["idempotency_key"],json=approved).status_code==200 and len(calls)==1
    body.update(question='举个例子',context='queue')
    p=post(url,json=body).json()['preview']
    assert p and len(calls)==1
    post(url,p['idempotency_key'],json=dict(body,allow_remote=True,consent_token=p['token']))
    assert calls[-1]['context']=='queue'


def test_no_source_and_fabrication(chat):
    post,path,calls=chat
    url=path+'/chat'
    assert post(url,json={"question":"test","revision":1}).json()["preview"] is None
    rev=post(path+'/sources',data={"role":"exercise","text":"速度等于位移除以时间"}).json()["revision"]
    body={"revision":rev,"question":"速度 fake"}
    assert post(url,json=dict(body,role='slides')).json()['evidence']==[]
    p=post(url,json=body).json()['preview']
    result=post(url,p["idempotency_key"],json=dict(body,allow_remote=True,consent_token=p["token"])).json()
    assert not result['answer'] and result['evidence'] and len(calls)==1
    assert post(url,json=dict(body,revision=1)).status_code==409


def test_late_section_with_adjacent_lines_and_consent(chat):
    post, path, calls = chat
    text = "课程手册\n一、目录\n总则\n参加者可\n常规说明。\n第二章 光的折射\n光线从空气进入玻璃时，\n传播方向会发生变化。"
    rev = post(path+'/sources', data={"role":"exercise","text":text}).json()["revision"]
    body = {"revision":rev, "question":"请帮我讲讲第二章光的折射讲了什么？"}
    result = post(path+'/chat',json=body).json()
    snippets = result["preview"]["snippets"]
    assert "传播方向会发生变化" in "".join(snippets)
    assert all(s in text for s in snippets) and not calls
    p = result["preview"]
    post(path+'/chat',p["idempotency_key"],json=dict(body,allow_remote=True,consent_token=p["token"]))
    assert [s["text"] for s in calls[0]["sources"]] == snippets


def test_chat_overview_samples_later_pages(chat):
    post,path,calls=chat
    rev=post(path+'/sources',data={"role":"slides"},files=pdf(
        "Title","Contents","Intro","Notes","Plants need sunlight to grow.",
        "Roots absorb water and nutrients from soil.")).json()["revision"]
    r=post(path+'/chat',json={"question":"概括这份资料的核心内容","revision":rev}).json()
    assert any("Roots absorb" in s for s in r["preview"]["snippets"])
    assert not calls


def test_numbered_topic_takes_precedence_over_generic_terms(chat):
    post,path,calls=chat
    text = "第一节 声音\n声音的传播需要介质。\n第二节 光学\n入射角等于反射角。\n第三节 总结\n具体要求见附录。"
    rev=post(path+'/sources',data={"role":"exercise","text":text}).json()["revision"]
    r=post(path+'/chat',json={"question":"第二节的具体要求是什么？","revision":rev}).json()
    snippets = "".join(r["preview"]["snippets"])
    assert "第二节" in snippets and "入射角" in snippets and "第一节" not in snippets
    assert not calls


def test_chat_dynamic_allowance_and_references():
    from app.api.chat import prepare_chat, check_reply
    from app.providers.base import ModelTask
    from app.providers.platform import serialized_messages
    from app.services.budget import Budget
    items = [dict(role="exercise", quote=f"第{i}项内容说明与计算条件，务必按照单位换算。") for i in range(12)]
    task = ModelTask("test","chat","test-model","chat.v1",{"question":"请总结本章。"},0,45000)
    for limit in (1400,2000,2800,4000):
        t,chosen = prepare_chat(task,items,limit)
        assert chosen and chosen[0] == items[0]
        assert Budget(limit).reserve(serialized_messages(t),2320,t.max_output_tokens)
        assert [s["text"] for s in t.payload["sources"]] == [i["quote"] for i in chosen]
        if limit >= 2800:
            assert t.max_output_tokens >= 1200
        assert check_reply(json.dumps({"answer":"a","refs":[{"index":len(chosen),"quote":chosen[-1]["quote"]}]}),chosen)
    assert not prepare_chat(task,items,500)[1]


def test_length_finish_drops_even_valid_partial_answer(chat):
    post,path,calls=chat
    rev=post(path+'/sources',data={"role":"exercise","text":"速度等于位移除以时间。"}).json()['revision']
    body={"revision":rev,"question":"simulate length"}
    p=post(path+'/chat',json=body).json()['preview']
    r=post(path+'/chat',p['idempotency_key'],json=dict(body,allow_remote=True,consent_token=p['token'])).json()
    assert '输出长度上限' in r['notice'] and not r['answer']
    assert len(calls)==1 and r['evidence'] and r['preview'] is None


@pytest.mark.parametrize("role",["textbook","slides","exercise"])
@pytest.mark.parametrize("mode",["strict","tutor"])
def test_single_material_mode_and_consent(chat,role,mode):
    post,path,calls=chat
    rev=post(path+"/sources",data={"role":role},files=pdf("distance equals speed times time")).json()["revision"]
    body={"revision":rev,"question":"distance","mode":mode}
    url=path+"/chat"
    local=post(url,json=body).json()
    p=local["preview"]
    assert local["mode"]==mode and p and not calls
    assert {e["role"] for e in local["evidence"]}=={role}
    approved=dict(body,allow_remote=True,consent_token=p["token"])
    other="strict" if mode=="tutor" else "tutor"
    assert post(url,p["idempotency_key"],json=dict(approved,mode=other)).status_code==403
    assert not calls
    p=post(url,json=dict(body,role=role)).json()["preview"]
    result=post(url,p["idempotency_key"],json=dict(approved,role=role,consent_token=p["token"])).json()
    assert result["answer"]=="解释" and result["evidence"][0]["quote"]==p["snippets"][0]
    assert result["supplement"]==("补充例子" if mode=="tutor" else "")
    assert result["mode"]==mode and len(calls)==1


def test_unreferenced_tutoring_is_never_shown_as_evidence(chat):
    post,path,calls=chat
    rev=post(path+"/sources",data={"role":"exercise","text":"一个人以每秒三米前进，十秒走几米？"}).json()["revision"]
    for mode in ("tutor","strict"):
        body={"revision":rev,"question":"only supplement","mode":mode}
        p=post(path+"/chat",json=body).json()["preview"]
        r=post(path+"/chat",p["idempotency_key"],json=dict(body,allow_remote=True,consent_token=p["token"])).json()
        assert not r["answer"] and not r["preview"]
        if mode=="tutor":
            assert r["supplement"] and not r["evidence"]
        else:
            assert not r["supplement"] and "核对" in r["notice"]
    assert len(calls)==2


def test_tutor_rejects_fabricated_reference_and_missing_source(chat):
    post,path,calls=chat
    body={"revision":1,"mode":"tutor","question":"fake"}
    assert post(path+"/chat",json=body).json()["preview"] is None
    assert post(path+"/chat",json=dict(body,mode="other")).status_code==400
    body["revision"]=post(path+"/sources",data={"role":"exercise","text":"水的沸点受气压影响"}).json()["revision"]
    assert not post(path+"/chat",json=dict(body,role="slides")).json()["preview"]
    p=post(path+"/chat",json=body).json()["preview"]
    r=post(path+"/chat",p["idempotency_key"],json=dict(body,allow_remote=True,consent_token=p["token"])).json()
    assert not r["answer"] and not r["supplement"] and "核对" in r["notice"]
