"""Home Assistant tests for separate class hours and unavailable modules (synthetic data)."""
from datetime import timedelta
from unittest.mock import patch
import pytest
from homeassistant.util import dt as dt_util
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from custom_components.schulmanager_online.api import SchulmanagerAPI

@pytest.fixture(autouse=True)
def _en(enable_custom_integrations): yield

GRID={1:("07:30:00","08:15:00"),2:("09:00:00","09:45:00")}
KID={1:{"id":101,"firstname":"Anna","lastname":"Test","classId":1},2:{"id":202,"firstname":"Ben","lastname":"Test","classId":2}}
class World:
    blocked=set(); fail=set()
W=World()
async def login(self,*,institution_id=None,user_id=None): self.token="t"; self.institution_id=institution_id; self.token_expires=dt_util.now().replace(tzinfo=None)+timedelta(hours=9)
async def students(self): return [dict(KID[self.institution_id])]
def days():
    d=dt_util.now().date(); m=d-timedelta(days=d.weekday()); return [m+timedelta(days=x) for x in range(14) if x%7<5]
async def call(self,reqs):
    out=[]; i=self.institution_id
    for r in reqs:
        n=r.get("endpointName") or r.get("method")
        if (i,n) in W.blocked: out.append({"status":403}); continue
        if (i,n) in W.fail: out.append({"status":500}); continue
        if n=="get-class-hours": d=[{"id":1,"number":"1","from":GRID[i][0],"until":GRID[i][1]}]
        elif n=="get-actual-lessons": d=[{"date":day.isoformat(),"classHour":{"id":1,"number":"1"},"type":"regularLesson","actualLesson":{"subject":{"name":f"Fach{i}","abbreviation":"F"},"room":{"name":"R"},"teachers":[]}} for day in days()]
        elif n=="get-homework": d=[{"date":dt_util.now().date().isoformat(),"subject":"Ma","homework":"S. 1"}]
        elif n == "get-active-modules": d = [{"name": "classbook"}]
        elif n == "get-settings": d = {"classbook": {"homeworkIsVisibleForStudents": True}}
        elif n=="get-institution": d={"id":i,"name":f"Schule {i}","city":"X"}
        else: d=[]
        out.append({"status":200,"data":d})
    return {"results":out}
async def setup(hass):
    e=MockConfigEntry(domain="schulmanager_online",data={"email":"a@example.com","password":"x","schools":[{"id":1,"name":"S1"},{"id":2,"name":"S2"}]},options={}); e.add_to_hass(hass)
    ok=await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(); return e,ok
@pytest.fixture
def api():
    W.blocked=set(); W.fail=set()
    with patch.object(SchulmanagerAPI,"authenticate",login),patch.object(SchulmanagerAPI,"get_students",students),patch.object(SchulmanagerAPI,"_make_api_call",call),patch("custom_components.schulmanager_online._register_custom_cards"): yield
def coord(hass,e): return hass.data["schulmanager_online"][e.entry_id]["coordinator"]
def times(c,s): return {l.get("start_time") for l in c.data["students"][s]["schedule"] if l.get("subject") and not l.get("is_free_hour") and l.get("type")!="freeHour"}
async def test_two_schools_own_times(hass,api):
    e,ok=await setup(hass); assert ok; c=coord(hass,e)
    assert times(c,101)=={"07:30:00"} and times(c,202)=={"09:00:00"}
    starts={s.entity_id:s.state for s in hass.states.async_all() if "school_start" in s.entity_id}; print(starts); assert set(starts.values())=={"07:30","09:00"}
    for _ in range(2): await c.async_refresh()
    assert times(c,101)=={"07:30:00"} and times(c,202)=={"09:00:00"}
async def test_blocked_module_only_hits_one_child(hass,api):
    W.blocked={(1,"get-actual-lessons")}; e,ok=await setup(hass); assert ok; c=coord(hass,e)
    ids=[x.entity_id for x in er.async_entries_for_config_entry(er.async_get(hass),e.entry_id)]
    a=[x for x in ids if "anna" in x]; b=[x for x in ids if "ben" in x]; print(len(a),len(b)); assert not any("lesson" in x for x in a) and any("homework" in x for x in a) and any("lesson" in x for x in b)
    assert c.data["students"][101]["homework"]["data"] and times(c,202)=={"09:00:00"}
async def test_temporary_error_keeps_schedule(hass,api):
    e,ok=await setup(hass); c=coord(hass,e); W.fail={(1,"get-actual-lessons")}; await c.async_refresh()
    assert times(c,101)=={"07:30:00"} and times(c,202)=={"09:00:00"}
