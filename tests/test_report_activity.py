import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from date_range import resolve_date_range
from report_activity import activity_payload, period_defaults, select_chart

class PresetTests(unittest.TestCase):
    def test_preset_defaults(self):
        now=datetime(2026,12,16,3,59)
        for preset,first,last in (("daily","2026-12-14","2026-12-15"),("weekly","2026-12-08","2026-12-15"),("monthly","2026-11-01","2026-12-01")):
            with self.subTest(preset=preset):
                d=resolve_date_range(now=now,**period_defaults(preset,"04:00",now))
                self.assertEqual((str(d.start.date()),str(d.end.date())),(first,last))

    def test_auto_and_override(self):
        for start,end,want in (("2026-12-15","2026-12-15","bar"),("2026-12-09","2026-12-15","dashboard"),("2026-12-01","2026-12-31","dashboard"),("2026-12-01","2027-01-01","line")):
            d=resolve_date_range(start_value=start,end_value=end)
            self.assertEqual(select_chart(d),want)
            self.assertEqual(select_chart(d,"line"),"line")
        with self.assertRaises(ValueError):
            select_chart(d,"heatmap")
        self.assertNotIn("activity_heatmap",activity_payload([],d))

    def test_midnight_partial_range_hour_and_counts(self):
        a=resolve_date_range(start_value="2026-12-14 21:50",end_value="2026-12-15 05:10")
        moments=[datetime(2026,12,14,21,49),datetime(2026,12,14,21,50),datetime(2026,12,15,3,59),
                 datetime(2026,12,15,4),datetime(2026,12,15,5,9),datetime(2026,12,15,5,10)]
        p=activity_payload([{"timestamp":m.timestamp()} for m in moments],a,truncated=True)
        h=p["activity_heatmap"]
        self.assertEqual(h["totals"],[2,2])
        self.assertEqual(h["rows"][0][23],1)
        self.assertEqual(h["rows"][1][0],1)
        self.assertEqual(h["rows"][1][1],1)
        self.assertIsNone(h["rows"][0][16])
        self.assertEqual(h["rows"][0][18],0)
        self.assertIsNone(h["rows"][1][2])
        self.assertIs(p["activity_truncated"],True)

    def test_non_hour_day_boundary_and_empty_day(self):
        d=resolve_date_range(date_value="2026-12-15",day_start="04:30")
        p=activity_payload([{"timestamp":datetime(2026,12,16,4,29).timestamp()}],d)
        self.assertEqual(p["activity"][0]["label"],"04:30")
        self.assertEqual(p["activity"][-1]["count"],1)
        empty=activity_payload([],d,"heatmap")
        self.assertEqual(empty["activity_heatmap"]["rows"],[[0]*24])

if __name__=="__main__":
    unittest.main()
