import unittest
from datetime import datetime
from salad.schedule import KST, next_week_dates, schedule_due, next_execution, validate_settings

class ScheduleTests(unittest.TestCase):
    def test_next_week_crosses_year_and_handles_sunday(self):
        self.assertEqual(next_week_dates(datetime(2026,12,31,12,tzinfo=KST),[0,4]), ['2027-01-04','2027-01-08'])
        self.assertEqual(next_week_dates(datetime(2026,11,8,12,tzinfo=KST),[0]), ['2026-11-09'])
    def test_monday_execution_window_and_disabled(self):
        cfg={'enabled':True,'hour':9,'minute':0,'weekdays':[0,1,2,3,4]}
        for day,hour,minute,want in [(9,8,59,False),(9,9,0,True),(9,23,59,True),(6,11,0,False),(10,11,0,False)]:
            self.assertEqual(schedule_due(datetime(2026,11,day,hour,minute,tzinfo=KST),cfg),want)
        cfg['enabled']=False
        self.assertFalse(schedule_due(datetime(2026,11,9,9,tzinfo=KST),cfg))
    def test_next_execution_does_not_schedule_past_cutoff(self):
        cfg={'enabled':True,'hour':10,'minute':0,'weekdays':[0]}
        self.assertEqual(next_execution(datetime(2026,11,9,16,tzinfo=KST),cfg).isoformat(),'2026-11-16T10:00:00+09:00')
    def test_invalid_settings_are_rejected(self):
        base={'enabled':False,'hour':10,'minute':0,'weekdays':[0]}
        for patch in [{'hour':16},{'minute':60},{'weekdays':[]},{'weekdays':[5]},{'enabled':'false'},{'hour':True},{'weekdays':[0,0]}]:
            with self.assertRaises(ValueError): validate_settings(base|patch)
