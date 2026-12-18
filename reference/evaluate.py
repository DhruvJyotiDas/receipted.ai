"""Reference arithmetic on one synthetic tenant's normalized facts. Python 3.10+."""
from decimal import Decimal as D
from pathlib import Path
import json

ROOT = Path(__file__).parent
def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))

def number(value):
    if not isinstance(value, (int, str)) or isinstance(value, bool):
        raise ValueError("Use a decimal string or integer")
    n = D(value)
    if not n.is_finite() or n < 0:
        raise ValueError("Expected a finite nonnegative quantity")
    return n

def classify(policy, facts):
    if facts.get("conflict"):
        return None
    for rule in policy["rules"]:
        if all(facts.get(k) is v for k,v in rule["all"].items()):
            return rule["label"]
    return None

def calculate(events, policy, view="scenario"):
    """Collapse equal event deliveries, then apply unique keyed amounts and reversals."""
    levels = ("observed", "modelled", "scenario")
    allowed = levels[:levels.index(view)+1]
    ids, tasks, entries, reversals = {}, {}, {}, set()
    for e in events:
        key = (e["source"],e["id"])
        if key in ids and ids[key] != e:
            raise ValueError("Changed event with the same identity")
        ids[key] = e
    for e in ids.values():
        if e["kind"] == "reverse":
            reversals.add(tuple(e["target"]))
        elif e["kind"] == "task":
            key=e["transaction"]
            payload={k:v for k,v in e.items() if k not in ("source","id")}
            if tasks.setdefault(key,payload)!=payload:
                raise ValueError("Conflicting task facts")
        else:
            raise ValueError("Unknown event")
    rows=[]
    for key,t in sorted(tasks.items()):
        if t["currency"] != policy["currency"] or t["release"] != policy["release"]:
            raise ValueError("Currency or policy mismatch")
        label=classify(policy,t["facts"])
        cost=sum((number(t["usage"][unit])*number(rate) for unit,rate in policy["rates"].items()),D(0))
        if set(t["usage"]) != set(policy["rates"]):
            raise ValueError("Unexpected unit")
        row=dict(transaction=key,journey=t["journey"],channel=t["channel"],team=t["team"],
                 period=t["period"],outcome=label,cost=cost,benefit=D(0),loss=D(0),complete=label is not None)
        rows.append(row)
        if label is None:
            continue
        for item in policy["effects"][label]:
            unique=(t["journey"] if item["scope"]=="journey" else key,item["name"])
            if unique in entries:
                raise ValueError("Multiple owners of an economic effect")
            entries[unique]=True
            if unique in reversals:
                continue
            if item["basis"] not in allowed:
                if item["basis"]!="scenario":
                    row["complete"]=False
                continue
            amount=t["evidence"][item["field"]] if "field" in item else item["amount"]
            row[item["kind"]]+=number(amount)
    if reversals - set(entries):
        raise ValueError("Unmatched reversal")
    for r in rows:
        r["net"]=r["benefit"]-r["loss"]-r["cost"] if r["complete"] else None
        r["roi_pct"]=100*r["net"]/r["cost"] if r["complete"] and r["cost"] else None
    return rows

def aggregate(rows,group=None):
    totals={}
    for r in rows:
        k=r[group] if group else "all"
        a=totals.setdefault(k,dict(count=0,pending=0,cost=D(0),benefit=D(0),loss=D(0)))
        for f in ("cost","benefit","loss"):
            a[f]+=r[f]
        a["count"]+=1
        a["pending"]+=int(not r["complete"])
    for a in totals.values():
        a["net"]=a["benefit"]-a["loss"]-a["cost"] if not a["pending"] else None
        a["roi_pct"]=100*a["net"]/a["cost"] if a["cost"] and not a["pending"] else None
    return totals

if __name__=="__main__":
    events,policy=load("journey.json"),load("packs/chat.json")
    for view in ("observed","modelled","scenario"):
        rows=calculate(events,policy,view)
        print(view,json.dumps(aggregate(rows),default=str))
        if view=="scenario":
            print(json.dumps(rows,default=str,indent=2))
    print("after reversal",json.dumps(aggregate(calculate(events+load("reversal.json"),policy)),default=str))
