from evaluate import ROOT, D, calculate, classify, aggregate, load
import unittest
from copy import deepcopy
from itertools import permutations

class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.e,self.p,self.r=load("journey.json"),load("packs/chat.json"),load("reversal.json")
    def totals(self,events,view="scenario"):
        return aggregate(calculate(events,self.p,view))["all"]
    def test_seven_packs(self):
        paths=list((ROOT/"packs").glob("*.json"))
        self.assertEqual(len(paths),7)
        for path in paths:
            p=load(path)
            for rule in p["rules"]:
                with self.subTest(pack=p["release"],label=rule["label"]):
                    t=dict(self.e[0],release=p['release'],facts=rule['all'],usage={unit:"1" for unit in p["rates"]})
                    self.assertEqual(calculate([t],p)[0]["outcome"],rule["label"])
    def test_observed_partial(self):
        t=self.totals(self.e,"observed")
        self.assertIsNone(t["roi_pct"])
        self.assertEqual(t["cost"]+t["loss"],D("5.50"))
    def test_modelled(self):
        self.assertEqual(self.totals(self.e,"modelled")["roi_pct"],20)
    def test_scenario(self):
        t=self.totals(self.e)
        self.assertEqual((t["cost"],t["net"],t["roi_pct"]),(D("2.5"),D("-0.5"),-20))
    def test_groups(self):
        for k in ("period","journey","team","channel"):
            self.assertEqual(sum(t["net"] for t in aggregate(calculate(self.e,self.p),k).values()),D("-0.50"))
    def test_reversal_order(self):
        for seq in permutations(self.e+self.r):
            self.assertEqual(self.totals(seq+seq)["net"],D("-6.50"))
        self.assertEqual(self.totals(self.e)["net"],D("-0.50"))
    def test_duplicate_delivery(self):
        self.assertEqual(self.totals(self.e*3),self.totals(self.e))
    def test_changed_id_payload(self):
        with self.assertRaises(ValueError): self.totals(self.e+[dict(self.e[0],channel="other")])
    def test_ambiguous_ownership(self):
        with self.assertRaises(ValueError):self.totals(self.e+[dict(self.e[-1],id="dup",transaction="other")])
    def test_bad_inputs(self):
        for fields in (dict(currency="EUR"),dict(release="chat-2"),dict(usage=dict(self.e[0]['usage'],direct_usd="NaN"))):
            with self.assertRaises(ValueError):self.totals([dict(self.e[0],**fields)])
    def test_incomplete(self):
        self.assertIsNone(classify(self.p,{"overdue":True,"expected":True,"responded":False,"feed_healthy":False}))
        self.assertIsNone(classify(self.p,{"conflict":True,"settled_correctly":True}))
    def test_zero(self):
        self.e[0]["usage"]["direct_usd"]="0"
        self.assertIsNone(self.totals(self.e[:1])["roi_pct"])
    def test_shadow(self):
        q=deepcopy(self.p)
        q["effects"]["looped"][0]["amount"]="10"
        self.assertEqual(aggregate(calculate(self.e,q))["all"]["net"],D("-9.50"))
        self.assertEqual(self.totals(self.e)["net"],D("-0.50"))
if __name__=="__main__":unittest.main()
