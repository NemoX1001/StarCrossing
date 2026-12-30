"""Shared-snapshot arithmetic, including cases lost by aggregate-first weighting."""
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import tempfile
import unittest

from starcrossing import dispatch, metrics, observations, reporting, views
from starcrossing.adapters import DispatchError

NOW = datetime.fromisoformat("2026-12-28T00:00:00+08:00")
WEEK = "2026-12-21"
RATES = dict(version="1",unit="points_per_million",
             prices={("A","standard"):[200,10,1000],("B","standard"):[50,2.5,250]})
FULL = dict(input_tokens=100,cached_input_tokens=25,output_tokens=200,total_tokens=300)


def request(usage=FULL,model="A",code="A",**changes):
    r=dict(usage=usage,reported_model=model,project=code,speed="standard",inclusive=True)
    return dict(r,**changes)


def history(**changes):
    return dict(dict(start_time="2026-12-22T00:00:00Z",execution_status="SUCCESS",dry_run=False,
                     invoked=True,duration_seconds=1,usage=FULL,requested_model="private-name"),**changes)


def report(rows=(),account=None,config=None):
    config = config or dispatch.load_config(dispatch.ROOT/"default.toml")
    return reporting.build(rows,config,account or {"status":"NOT_CONFIGURED"},monday=WEEK,now=NOW)


def embedded(html):
    return json.loads(re.search(r'<script type="application/json" id="snapshot">(.*?)</script>',html,re.S)[1])


class WeightTests(unittest.TestCase):
    def total(self,*rows):
        return metrics.aggregate(rows,RATES)["all"]

    def test_model_changed_but_identical_token_aggregates(self):
        a,b=(self.total(request(model=m)) for m in ("A","B"))
        self.assertEqual(a["tokens"],b["tokens"])
        self.assertEqual(Decimal(a["points"]),4*Decimal(b["points"]))
        self.assertEqual(Decimal(a["points"]),Decimal("0.21525"))

    def test_partial_rows_never_stitched_together(self):
        i=dict(input_tokens=100,cached_input_tokens=25)
        o=dict(output_tokens=200)
        a=self.total(request({**i,**o}),request(None))
        b=metrics.aggregate([request(i),request(o)],RATES)
        self.assertEqual(a["tokens"],b["all"]["tokens"])
        self.assertEqual(a["eligible"],1)
        self.assertEqual(b["all"]["eligible"],0)
        self.assertIsNone(b["projects"]["A"]["share_pct"]["points"])

    def test_mixed_model_and_unknown_group(self):
        o=metrics.aggregate([request(),request(model="B",code=None)],RATES)
        self.assertEqual(o["projects"]["A"]["share_pct"]["points"],80)
        self.assertEqual(o["projects"]["unassigned"]["share_pct"]["points"],20)

    def test_zero_distinct_from_missing(self):
        zero=request(dict.fromkeys(FULL,0))
        o=metrics.aggregate([zero,request(None)],RATES)
        self.assertEqual(o["all"]["points"],"0")
        self.assertEqual(o["all"]["coverage"]["total"],1)
        self.assertIsNone(o["projects"]["A"]["share_pct"]["points"])
        self.assertIsNone(o["projects"]["A"]["share_pct"]["total"])

    def test_unknowns_do_not_destroy_reported_fields(self):
        for row in [request(model=None),request(speed=None),request(speed="unknown"),
                    request(inclusive=None),request(model="other")]:
            r=self.total(row)
            self.assertEqual(r["eligible"],0)
            self.assertIsNone(r["points"])
            self.assertTrue(r["reasons"])
            self.assertEqual(r["tokens"]["total"],300)
        for rates in (None,dict(RATES,unit="unknown"),dict(RATES,version=None)):
            self.assertEqual(metrics.aggregate([request()],rates)["all"]["eligible"],0)

    def test_no_recount_reasoning(self):
        row=request(dict(FULL,reasoning_output_tokens=17,cache_write_input_tokens=12))
        self.assertEqual(self.total(row),self.total(request()))

    def test_inconsistent_usage_quarantined(self):
        for bad in (dict(FULL,cached_input_tokens=101),dict(FULL,total_tokens=299),
                    dict(output_tokens=55,total_tokens=5),dict(input_tokens=100,total_tokens=1)):
            result=self.total(request(bad))
            self.assertEqual(result["reasons"],{"INCONSISTENT_USAGE":1})
            self.assertIsNone(result["tokens"]["total"])

    def test_invalid_counter(self):
        for v in (-1,False,2.1,"3",2**53):
            row=request(dict(FULL,input_tokens=v))
            self.assertEqual(self.total(row)["eligible"],0)
            self.assertIsNone(self.total(row)["tokens"]["input"])

    def test_decimal_accumulation_before_rounding(self):
        a=self.total(*[request(dict(input_tokens=1,cached_input_tokens=1,output_tokens=0),model="B")]*1000)
        self.assertEqual(Decimal(a["points"]),Decimal("0.0025"))

    def test_demonstration_values(self):
        r=reporting.demo(NOW)
        c=r["controller"]
        self.assertEqual((c["all"]["attempts"],c["all"]["eligible"]),(58,54))
        self.assertEqual(c["all"]["tokens"],dict(total=400000,input=335000,uncached_input=135000,cached_input=200000,output=65000))
        self.assertEqual(set(c["all"]["coverage"].values()),{54})
        self.assertEqual([v["share_pct"]["total"] for v in c["projects"].values()],[45,25,20,10])
        self.assertEqual([views.pts(v["points"]) for v in c["projects"].values()],["22.35","35.40","25.08","11.17"])
        self.assertEqual(views.pts(c["all"]["points"]),"94.00")
        self.assertEqual(views.pct(c["projects"]["B"]["share_pct"]["points"]),"37.7%")
        self.assertEqual(views.pts(r["alternate"]["all"]["points"]),"67.45")
        self.assertEqual(views.pct(r["alternate"]["projects"]["B"]["share_pct"]["points"]),"13.1%")
        d=r["dispatch"]
        self.assertEqual((d["records"],d["all"]["attempts"],d["success"],d["all"]["coverage"]["total"]),(61,56,52,44))
        self.assertEqual(len(r["account"]["daily"]["days"]),7)
        self.assertEqual(r["account"]["daily"]["tokens"],648000)
        self.assertIsNone(r["project_subscription"])


class PeriodTests(unittest.TestCase):
    def test_period_boundaries(self):
        rows=[history(start_time=t) for t in ["2026-12-20T15:59:59Z","2026-12-20T16:00:00Z",
                                              "2026-12-27T15:59:59Z","2026-12-27T16:00:00Z","bad"]]
        d=report(rows)["dispatch"]
        self.assertEqual(d["records"],2)
        self.assertEqual(d["excluded"]["outside"],2)
        self.assertEqual(d["excluded"]["invalid"],1)
        self.assertEqual(metrics.period(None,NOW),metrics.period(WEEK,NOW))

    def test_rolling_is_not_rounded_to_dates(self):
        start,end=metrics.period(None,datetime(2026,12,23,3,4,5,tzinfo=timezone.utc))
        self.assertEqual(start.isoformat(),"2026-12-16T11:04:05+08:00")
        self.assertEqual(end.isoformat(),"2026-12-23T11:04:05+08:00")
        for week in ("bad","2026-12-22","2026-02-30"):
            with self.assertRaises(DispatchError):metrics.period(week,NOW)

    def test_exact_path_only_and_aliases(self):
        with tempfile.TemporaryDirectory() as t:
            a=Path(t)/"root"
            child=a/"child"
            child.mkdir(parents=True)
            work=Path(t)/"worktree"
            work.mkdir()
            alias=Path(t)/"link"
            alias.symlink_to(child)
            roots=[a,child,work]
            rows=[history(workspace_hash=dispatch.digest(p.resolve())) for p in (a,a,child,child,work)]
            spec=dict(version=1,roots=[])
            for path,total in zip((a,alias,work),(2,4,5)):
                spec["roots"].append(dict(code="A",path=str(path)))
                result,_=reporting.dispatch_stats(rows,spec,metrics.period(WEEK,NOW))
                self.assertEqual(result["projects"]["A"]["attempts"],total)
            spec["roots"] += [dict(code="B",path=str(child)),dict(code="C",path=str(work/"missing"))]
            result,_=reporting.dispatch_stats(rows,spec,metrics.period(WEEK,NOW))
            self.assertEqual(result["mapping"]["conflicts"],1)
            self.assertEqual(result["mapping"]["unresolved"],1)
            self.assertEqual(result["projects"]["unassigned"]["attempts"],2)

    def test_presence_and_noninvoked(self):
        empty=report()
        self.assertEqual(empty["dispatch"]["state"],"NO_EVENTS")
        self.assertEqual(empty["controller"]["state"],"NOT_CONNECTED")
        self.assertNotIn("demo-standard",views.html(empty))
        d=report([history(invoked=False),history(dry_run=True),history(usage=None)])["dispatch"]
        self.assertEqual((d["records"],d["not_started"],d["all"]["attempts"]),(2,1,1))
        self.assertEqual(d["state"],"NO_USAGE")

    def test_legacy_requested_model_never_authorizes_weighting(self):
        obj=report([history()])
        d=obj["dispatch"]
        self.assertEqual(d["all"]["eligible"],0)
        self.assertIsNone(d["all"]["tokens"]["uncached_input"])
        self.assertEqual(d["state"],"UNASSIGNED_USAGE")
        self.assertNotIn("private-name",json.dumps(obj))
        self.assertEqual(obj["controller"]["state"],"NOT_CONNECTED")

    def test_escape_all_label_contexts(self):
        obj=report([history()])
        marker='</script><img src=x onerror="evil">'
        rows=obj["dispatch"]["projects"]
        rows[marker]=rows.pop("unassigned")
        html=views.html(obj)
        self.assertNotIn(marker,html)
        self.assertIn("&lt;/script&gt;&lt;img",html)
        self.assertEqual(embedded(html),obj)


class ObservationTests(unittest.TestCase):
    def test_single_week_duplicate_view_and_no_reset(self):
        pool=dict(primary=dict(usedPercent=82,windowDurationMins=10080))
        q=observations.snapshot(dict(rateLimits=pool,rateLimitsByLimitId={"hidden":pool}),threshold=25)
        self.assertEqual(len(q["windows"]),1)
        self.assertTrue(reporting.advice(q)["below_reserve"])
        self.assertIsNone(q["windows"][0]["reset"])
        self.assertNotIn("hidden",json.dumps(q))
        q["reserve_weekly_pct"]=18
        self.assertFalse(reporting.advice(q)["below_reserve"])

    def test_invalid_windows_and_zero(self):
        for used in (None,False,1.2,-1,101):
            q=observations.snapshot(dict(rateLimits=dict(primary=dict(usedPercent=used))))
            self.assertNotEqual(q["status"],"SUCCESS")
        q=observations.snapshot(dict(rateLimits=dict(primary=dict(usedPercent=100))))
        self.assertEqual(q["windows"][0]["remaining_pct"],0)

    def test_duplicate_dates_all_rejected(self):
        days=[dict(startDate=k,tokens=v) for k,v in [("2026-02-30",1),(WEEK,1),(WEEK,1),("2026-12-22",False),("2026-12-23",0)]]
        d=observations.daily(dict(dailyUsageBuckets=days))
        self.assertEqual((d["tokens"],d["rejected"],len(d["days"])),(0,4,1))
        self.assertIsNone(d["timezone"])

    def test_one_day_is_not_weekly_curve(self):
        a=observations.snapshot(dict(rateLimits=dict(primary=dict(usedPercent=82,windowDurationMins=10080))),
                                dict(dailyUsageBuckets=[dict(startDate=WEEK,tokens=648000)]))
        r=report(account=a)
        self.assertEqual(r["dispatch"]["records"],0)
        self.assertEqual(r["account"]["daily"]["tokens"],648000)
        self.assertNotIn("<polyline",views.trend(a))
        self.assertNotIn("倒计时",views.html(r))
        self.assertIsNone(observations.daily({})["tokens"])

    def test_same_snapshot_across_outputs(self):
        s=reporting.demo(NOW)
        html=views.html(s)
        text=views.text(s)
        self.assertEqual(embedded(html),s)
        for value in ("94.00","37.7%","67.45","13.1%","648,000","400,000","54/58","44/56","92.9%"):
            self.assertIn(value,html)
            self.assertIn(value,text)
        for key in ("workspace_hash","task_id","requested_model","sample_no",'"start_time":', "transcript_path"):
            self.assertNotIn(key,html)
        self.assertNotRegex(html, r'(?:src|href)="(?:https?:|//)')

    def test_legacy_partition_counterexample(self):
        # Independent integer partitioning can hide mismatches in project totals.
        for count,components in [(14,(56000,20000,24000)),(12,(34000,28000,18000))]:
            rows=[]
            for i in range(count):
                def share(v):
                    return v//count+int(i<v%count)
                u,c,o=map(share,components)
                rows.append(request(dict(input_tokens=u+c,cached_input_tokens=c,
                                        output_tokens=o,total_tokens=share(sum(components)))))
            totals=metrics.aggregate(rows,RATES)["all"]
            self.assertEqual(totals["reasons"]["INCONSISTENT_USAGE"],8)
            self.assertEqual(totals["eligible"],count-8)

    def test_multibucket_ambiguous_week(self):
        pool=dict(primary=dict(usedPercent=40,windowDurationMins=10080))
        obj=observations.snapshot({"rateLimitsByLimitId":{"a":pool,"b":pool},"rateLimits":pool},threshold=90)
        self.assertEqual(len(obj["windows"]),2)
        self.assertIsNone(reporting.advice(obj)["weekly"])
        self.assertIsNone(reporting.advice(obj)["below_reserve"])

    def test_unknown_day_zone_not_reconciled(self):
        days=[dict(startDate=f"2026-12-{i}",tokens=20) for i in range(21,28)]
        obj=observations.snapshot({},dict(dailyUsageBuckets=days))
        self.assertIsNone(obj["daily"]["timezone"])
        self.assertNotIn("<polyline",views.trend(obj))
        self.assertEqual(obj["daily"]["tokens"],140)
